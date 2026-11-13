"""Measure a synthetic playlist using only disposable data."""
import argparse
from dataclasses import replace
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

root = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser()
parser.add_argument('--run-disposable-benchmark', action='store_true')
parser.add_argument('--entries', type=int, default=1000, choices=range(1, 1001), metavar='1..1000')
parser.add_argument('--lyrics', type=int, default=1, choices=range(1, 1001), metavar='1..1000')
parser.add_argument('--articles', '--sources', dest='sources', type=int, default=1, choices=range(1, 101), metavar='1..100', help='Distinct synthetic articles from one RSS feed')
parser.add_argument('--compare-legacy', action='store_true', help='Compare the previous per-entry implementation on the same fixture')
args = parser.parse_args()
if not args.run_disposable_benchmark:
    parser.error('Explicit disposable benchmark required')
if args.lyrics > args.entries:
    parser.error('The number of lyrics cannot exceed the number of entries')
if args.sources > args.lyrics:
    parser.error('The number of articles cannot exceed the number of lyrics')
sys.path[:0] = [str(root / 'backend'), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from sqlalchemy import event
from sqlalchemy.orm import Session
from newsrs.models import PlaylistEntry
from test_job_queue import fixture_queue
from test_playlist import make_track

with tempfile.TemporaryDirectory(prefix='newsrs-playlist-benchmark-') as tmp:
    data = Path(tmp)
    patch = MonkeyPatch()
    _, engine, queue, spec, client, feed, article, xml, _ = fixture_queue(data, patch)
    try:
        sources=[article]
        if args.sources > 1:
            items=['<item><guid>1</guid><title>Zprava</title></item>']
            items.extend(f'<item><guid>{index}</guid><title>Syntetická zpráva {index}</title></item>' for index in range(2,args.sources+1))
            xml[0]=('<rss><channel>'+''.join(items)+'</channel></rss>').encode('utf-8')
            if client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code!=200:raise RuntimeError('Synthetic feed refresh failed')
            rows=client.get('/api/v1/articles',params={'limit':200}).json()
            if len(rows)!=args.sources:raise RuntimeError('Unexpected synthetic source count')
            sources=[article]+[row for row in rows if row['id']!=article['id']]
            for source in sources[1:]:
                if client.post(f"/api/v1/articles/{source['id']}/decision",json={'decision':'selected'}).status_code!=200:raise RuntimeError('Synthetic source selection failed')
        specs = [spec]
        for index in range(1, args.lyrics):
            source=sources[index % len(sources)]
            created = client.post('/api/v1/lyrics', json={'article_id':source['id'], 'article_revision_id':source['current_revision_id'], 'title':f'Syntetický text {index}', 'body':'Syntetický obsah'})
            if created.status_code != 201:
                raise RuntimeError('Synthetic lyric creation failed')
            lyric = created.json()
            approved = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id':lyric['current']['id']})
            if approved.status_code != 200:
                raise RuntimeError('Synthetic lyric approval failed')
            specs.append(replace(spec, lyric_revision_id=approved.json()['current']['id']))
        ids = []
        for index in range(args.entries):
            ids.append(make_track(data, queue, specs[index % len(specs)], f'synthetic-{index}'))
            if (index + 1) % 100 == 0:
                print(f'Prepared {index + 1} synthetic tracks', flush=True)
        with Session(engine) as session:
            session.add_all([PlaylistEntry(id=str(uuid4()), artifact_id=identifier, position=index)
                             for index, identifier in enumerate(ids)])
            session.commit()
        count = [0]
        def measure(*_args):
            count[0] += 1
        import newsrs.feeds as feeds
        make_engine = feeds.create_sqlite_engine
        def measured_engine(path):
            db = make_engine(path)
            event.listen(db, 'before_cursor_execute', measure)
            return db
        patch.setattr(feeds, 'create_sqlite_engine', measured_engine)
        times, queries, sizes, expected = [], [], [], None
        for _ in range(3):
            count[0] = 0
            started = time.monotonic()
            response = client.get('/api/v1/playlist')
            times.append(round(time.monotonic() - started, 3))
            queries.append(count[0]); sizes.append(len(response.content))
            payload = response.json()
            if response.status_code != 200 or len(payload['entries']) != args.entries or (expected is not None and payload != expected):
                raise RuntimeError('Synthetic playlist response invalid')
            expected = payload
        print({'entries':args.entries, 'seconds':times, 'sql_statements':queries,
               'response_bytes':sizes, 'synthetic_unapproved_tracks':True, 'distinct_lyrics':len(specs),'distinct_articles':len(sources)})
        if args.compare_legacy:
            from newsrs import playlist
            from newsrs.models import LyricRevision, LyricDocument, ArticleRevision
            def legacy_view(session, state, limit=None, after=None):
                entries = []; rows = playlist._entries(session); found = True
                if after is not None:
                    current = next((i for i, entry in enumerate(rows) if entry.id == after), None)
                    found = current is not None
                    rows = rows[current + 1:] if current is not None else []
                for entry in rows if limit is None else rows[:limit]:
                    artifact, job = playlist._track(session, entry.artifact_id)
                    lyric = session.get(LyricRevision, job.lyric_revision_id)
                    document = session.get(LyricDocument, lyric.document_id)
                    article = session.get(ArticleRevision, document.article_revision_id)
                    decision = playlist._latest_decision(session, artifact.id)
                    source_current, lyric_current = playlist._valid_source(session, job)
                    entries.append({'id':entry.id, 'artifact_id':artifact.id, 'title':lyric.title,
                        'source_title':document.source_title, 'article_title':article.title,
                        'duration_seconds':artifact.frames / artifact.sample_rate,
                        'approved':bool(decision and decision.decision == 'approved'),
                        'source_current':source_current, 'lyric_current':lyric_current,
                        'file_present':playlist._file_present(artifact)})
                result = {'revision':state.revision, 'entries':entries}
                if limit is not None: result.update(total=len(rows), current_found=found)
                return result
            patch.setattr(playlist, '_view', legacy_view)
            times, queries = [], []
            for _ in range(3):
                count[0] = 0; started = time.monotonic(); response = client.get('/api/v1/playlist')
                times.append(round(time.monotonic() - started, 3)); queries.append(count[0])
                if response.status_code != 200 or response.json() != expected:
                    raise RuntimeError('Legacy and current responses differ')
            print({'legacy_seconds':times, 'legacy_sql_statements':queries, 'responses_equal':True})
    finally:
        client.close(); engine.dispose(); patch.undo()
