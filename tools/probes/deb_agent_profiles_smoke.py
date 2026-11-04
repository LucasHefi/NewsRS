#!/usr/bin/env python3
"""Exercise packaged DEB agent API and MCP against disposable local data."""
import argparse
import asyncio
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import select
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

import httpx
from mcp import Client
from mcp.client.stdio import StdioServerParameters


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--run-synthetic-local', action='store_true')
    parser.add_argument('--simulate-obs-video', action='store_true')
    parser.add_argument('--check-news-write', action='store_true')
    parser.add_argument('--check-lyric-write', action='store_true')
    parser.add_argument('--check-job-write', action='store_true')
    parser.add_argument('--check-track-review', action='store_true')
    parser.add_argument('--unix', action='store_true', help='Use the private agent Unix socket.')
    args = parser.parse_args()
    if not args.run_synthetic_local:
        parser.error('Pass --run-synthetic-local to run with disposable data.')
    if args.check_lyric_write and not args.check_news_write:
        parser.error('Lyric creation requires the synthetic news-write fixture.')
    if args.check_job_write and not args.check_lyric_write:
        parser.error('Job checks require --check-lyric-write.')
    if args.check_track_review and not args.check_job_write:
        parser.error('Track review requires --check-job-write.')
    package = args.package.resolve(strict=True)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    if not re.fullmatch(r'[a-f0-9]{64}', args.expected_sha256) or digest != args.expected_sha256:
        parser.error('Package hash does not match.')
    with ExitStack() as stack, tempfile.TemporaryDirectory(prefix='newsrs-packaged-agent-') as directory:
        root = Path(directory); extracted = root / 'package'; extracted.mkdir()
        data = root / 'data'; data.mkdir(mode=0o700)
        subprocess.run(['dpkg-deb', '--extract', str(package), str(extracted)], check=True)
        library = extracted / 'usr/lib/newsrs-prototype/python'
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
        read_token, write_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        env = {'HOME': str(root), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
               'PYTHONPATH': str(library), 'PYTHONNOUSERSITE': '1', 'NEWSRS_DATA_DIR': str(data),
               'NEWSRS_AGENT_STREAM_SETTINGS_TOKEN': read_token,
               'NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN': write_token, 'NEWSRS_AGENT_AUDIO_PORT': str(port)}
        obs_tokens = ()
        if args.simulate_obs_video:
            project = Path(__file__).resolve().parents[2]
            sys.path[:0] = [str(project / 'backend'), str(project / 'backend/tests')]
            from test_obs_video_apply import FakeVideoObs
            fake_obs = stack.enter_context(FakeVideoObs())
            obs_tokens = (secrets.token_urlsafe(32), secrets.token_urlsafe(32))
            env.update(NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN=obs_tokens[0], NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN=obs_tokens[1],
                       NEWSRS_AGENT_OBS_VIDEO_PORT=str(fake_obs.port), NEWSRS_AGENT_OBS_VIDEO_PASSWORD='test-password')
        python = '/usr/bin/python3.14'
        subprocess.run([python, '-s', '-m', 'newsrs.migrate'], env=env, check=True, capture_output=True, timeout=30)
        candidate_id = None
        news_tokens = ()
        lyric_tokens = ()
        job_tokens = ()
        track_tokens = ()
        if args.check_track_review:
            track_tokens = tuple(secrets.token_urlsafe(32) for _ in range(3))
            env.update(NEWSRS_AGENT_TRACKS_TOKEN=track_tokens[0], NEWSRS_AGENT_TRACK_AUDIO_TOKEN=track_tokens[1],
                       NEWSRS_AGENT_TRACKS_WRITE_TOKEN=track_tokens[2])
        if args.check_job_write:
            job_tokens = tuple(secrets.token_urlsafe(32) for _ in range(3))
            env.update(NEWSRS_AGENT_JOBS_TOKEN=job_tokens[0], NEWSRS_AGENT_JOBS_WRITE_TOKEN=job_tokens[1],
                       NEWSRS_AGENT_JOBS_CANCEL_TOKEN=job_tokens[2], NEWSRS_MUSIC_WORKER_MODE='external')
        if args.check_lyric_write:
            lyric_tokens = (secrets.token_urlsafe(32), secrets.token_urlsafe(32))
            env.update(NEWSRS_AGENT_LYRICS_TOKEN=lyric_tokens[0], NEWSRS_AGENT_LYRICS_WRITE_TOKEN=lyric_tokens[1])
        if args.check_news_write:
            news_tokens = (secrets.token_urlsafe(32), secrets.token_urlsafe(32))
            env.update(NEWSRS_AGENT_NEWS_TOKEN=news_tokens[0], NEWSRS_AGENT_NEWS_WRITE_TOKEN=news_tokens[1])
            seed = '''from sqlalchemy.orm import Session
from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.models import Feed, Article
from newsrs.article_revisions import ensure_current_revision
engine=create_sqlite_engine(default_database_path())
with Session(engine) as session:
    feed=Feed(url='https://example.org/rss',title='Testovací zdroj'); session.add(feed); session.flush()
    article=Article(feed_id=feed.id,identity_key='a'*64,title='Fiktivní zpráva'); session.add(article); session.flush()
    ensure_current_revision(session,article); print(article.id); session.commit()
engine.dispose()
'''
            candidate_id = subprocess.run([python, '-s', '-c', seed], env=env, check=True, capture_output=True, text=True, timeout=30).stdout.strip()
            assert re.fullmatch(r'[0-9a-f-]{36}', candidate_id)
        # Only this disposable process simulates model availability and terms.
        bootstrap = '''from contextlib import nullcontext
from types import SimpleNamespace
from newsrs import music_api
music_api.license_for_model=lambda session,model:True
music_api.runtime_for_model=lambda model:SimpleNamespace(model_id=model)
music_api.verified_runtime=lambda runtime:nullcontext()
import runpy,sys
sys.argv=['newsrs.agent_audio_api',*sys.argv[1:]]
runpy.run_module('newsrs.agent_audio_api',run_name='__main__')'''
        launch = [python, '-s', '-c', bootstrap] if args.check_job_write else [python, '-s', '-m', 'newsrs.agent_audio_api']
        service = subprocess.Popen([*launch, *(['--unix'] if args.unix else ['--port', str(port)])],
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            if args.unix:
                if not select.select([service.stdout], [], [], 10)[0]:
                    raise RuntimeError('Packaged agent did not report its socket.')
                socket_path = service.stdout.readline().strip()
                if not socket_path.startswith('/'):
                    raise RuntimeError('Packaged agent reported an invalid socket.')
                env.pop('NEWSRS_AGENT_AUDIO_PORT')
                env['NEWSRS_AGENT_SOCKET'] = socket_path
            opener = build_opener(ProxyHandler({}))
            for _ in range(100):
                if service.poll() is not None:
                    raise RuntimeError('Packaged agent service stopped.')
                try:
                    if args.unix:
                        transport = httpx.HTTPTransport(uds=socket_path)
                        with httpx.Client(transport=transport, base_url='http://127.0.0.1', timeout=1, trust_env=False) as client:
                            response = client.get('/api/v1/stream-profiles', headers={'Authorization': 'Bearer ' + read_token})
                            assert response.status_code == 200 and response.json() == []
                    else:
                        request = Request(f'http://127.0.0.1:{port}/api/v1/stream-profiles',
                                          headers={'Authorization': 'Bearer ' + read_token})
                        with opener.open(request, timeout=1) as response:
                            assert json.loads(response.read()) == []
                    break
                except (URLError, httpx.HTTPError):
                    time.sleep(0.05)
            else:
                raise RuntimeError('Packaged agent service did not become ready.')

            async def exercise():
                params = StdioServerParameters(command=python, args=['-s', '-m', 'newsrs.mcp_audio_server'], env=env, cwd=str(root))
                async with Client(params) as client:
                    if args.check_news_write:
                        context = await client.call_tool('get_article_decision_context', {'article_id': candidate_id})
                        assert not context.is_error and context.structured_content['sequence'] == 0
                        request = {'article_id': candidate_id, 'decision': 'selected',
                                   'expected_revision_id': context.structured_content['revision_id'], 'expected_sequence': 0}
                        changed = await client.call_tool('decide_article', request)
                        assert not changed.is_error and changed.structured_content['context']['origin'] == 'agent'
                        assert (await client.call_tool('decide_article', request)).is_error
                        if args.check_lyric_write:
                            lyric_args = {'article_id':candidate_id, 'article_revision_id':context.structured_content['revision_id'],
                                          'request_key':str(uuid4()), 'title':'Zkušební text', 'body':'Fiktivní sloka'}
                            created = await client.call_tool('create_lyric_draft', lyric_args)
                            assert not created.is_error and created.structured_content['created']
                            assert set(created.structured_content)=={'document_id','original_revision_id','current_revision_id','created'}
                            document_id = created.structured_content['document_id']; revision_id = created.structured_content['original_revision_id']
                            repeated = await client.call_tool('create_lyric_draft', lyric_args)
                            assert not repeated.is_error and not repeated.structured_content['created'] and repeated.structured_content['document_id']==document_id
                            assert (await client.call_tool('create_lyric_draft', {**lyric_args,'body':'Jiná sloka'})).is_error
                            edit_args = {'document_id':document_id, 'expected_revision_id':revision_id,
                                         'title':'Zkušební text','body':'Upravená fiktivní sloka'}
                            edited = await client.call_tool('edit_lyric_draft', edit_args)
                            assert not edited.is_error and edited.structured_content['changed'] and edited.structured_content['status']=='draft'
                            assert (await client.call_tool('edit_lyric_draft', edit_args)).is_error
                            detail = await client.call_tool('get_lyric', {'document_id':document_id})
                            assert not detail.is_error and detail.structured_content['origin']=='agent' and detail.structured_content['current']['editor']=='agent'
                            history = await client.call_tool('list_lyric_revisions', {'document_id':document_id})
                            assert not history.is_error and len(history.structured_content['items'])==2 and all(x['editor']=='agent' for x in history.structured_content['items'])
                            if args.check_job_write:
                                approve = '''import sys
from sqlalchemy.orm import Session
from newsrs.db import create_sqlite_engine,default_database_path
from newsrs.lyrics import approve_lyric,ApproveInput
engine=create_sqlite_engine(default_database_path())
with Session(engine) as session:
    result=approve_lyric(sys.argv[1],ApproveInput(expected_revision_id=sys.argv[2]),session)
    print(result.current.id)
engine.dispose()'''
                                approved = subprocess.run([python,'-s','-c',approve,document_id,edited.structured_content['revision_id']],
                                                          env=env,check=True,capture_output=True,text=True,timeout=15).stdout.strip()
                                request={'request':{'request_key':str(uuid4()),'lyric_document_id':document_id,
                                                    'lyric_revision_id':approved,'duration_seconds':10,'steps':8}}
                                queued=await client.call_tool('enqueue_music_job',request)
                                assert not queued.is_error and queued.structured_content['created']
                                job_id=queued.structured_content['job_id']
                                assert not (await client.call_tool('enqueue_music_job',request)).structured_content['created']
                                context=await client.call_tool('get_job_control_context',{'job_id':job_id})
                                assert not context.is_error and context.structured_content['sequence']==1
                                cancel={'job_id':job_id,'expected_status':'queued','expected_sequence':1}
                                cancelled=await client.call_tool('cancel_music_job',cancel)
                                assert not cancelled.is_error and cancelled.structured_content['status']=='cancelled'
                                assert (await client.call_tool('cancel_music_job',cancel)).is_error
                                if args.check_track_review:
                                    import base64
                                    make_fixture='''import sys,wave,hashlib,json
from pathlib import Path
from newsrs.db import create_sqlite_engine,default_database_path
from newsrs.job_queue import JobQueue,JobSpec
engine=create_sqlite_engine(default_database_path());queue=JobQueue(engine)
job,_=queue.enqueue('synthetic-track',JobSpec(sys.argv[1],'yue2','test',10,42));lease=queue.claim()
folder=default_database_path().parent/'music-artifacts';folder.mkdir(mode=0o700,exist_ok=True)
audio=folder/(job.id+'.wav')
with wave.open(str(audio),'wb') as output:
    output.setnchannels(2);output.setsampwidth(2);output.setframerate(48000);output.writeframes(b'\\0\\0\\0\\0'*100)
raw=audio.read_bytes();digest=hashlib.sha256(raw).hexdigest()
queue.finish_artifact(job.id,lease.token,digest,{'bytes':len(raw),'frames':100,'sample_rate':48000,'channels':2,'sample_width':2})
print(json.dumps({'id':job.id,'sha256':digest,'size':len(raw)}));engine.dispose()'''
                                    fixture=json.loads(subprocess.run([python,'-s','-c',make_fixture,approved],env=env,check=True,capture_output=True,text=True,timeout=15).stdout)
                                    context=await client.call_tool('get_track_decision_context',{'artifact_id':fixture['id']})
                                    chunk=await client.call_tool('track_audio_read_chunk',{'artifact_id':fixture['id']})
                                    assert not context.is_error and not chunk.is_error and context.structured_content['sha256']==fixture['sha256']
                                    assert hashlib.sha256(base64.b64decode(chunk.structured_content['base64'])).hexdigest()==fixture['sha256']
                                    decision={'artifact_id':fixture['id'],'decision':'approved','expected_sequence':0,'expected_sha256':fixture['sha256']}
                                    result=await client.call_tool('decide_track',decision)
                                    assert not result.is_error and result.structured_content['decision']=='approved'
                                    assert (await client.call_tool('decide_track',decision)).is_error
                    result = await client.call_tool('create_stream_profile', {'draft': {'name': 'Zkušební profil', 'platform': 'custom'}})
                    assert not result.is_error
                    profile = result.structured_content
                    validation = await client.call_tool('validate_stream_profile', {'profile_id': profile['id']})
                    assert not validation.is_error and validation.structured_content['validation']['applied'] is False
                    draft = {**profile['draft'], 'video_kbps': 7200, 'expected_revision': 1}
                    if args.simulate_obs_video:
                        draft.update(width=1920, height=1080)
                    updated = await client.call_tool('update_stream_profile', {'profile_id': profile['id'], 'draft': draft})
                    assert not updated.is_error and updated.structured_content['revision'] == 2
                    assert (await client.call_tool('update_stream_profile', {'profile_id': profile['id'], 'draft': draft})).is_error
                    assert (await client.call_tool('get_stream_profile', {'profile_id': profile['id']})).structured_content['draft']['video_kbps'] == 7200
                    if args.simulate_obs_video:
                        preview = await client.call_tool('preview_stream_profile_apply', {'profile_id': profile['id'], 'expected_revision': 2})
                        assert not preview.is_error and preview.structured_content['ticket']
                        ticket = preview.structured_content['ticket']
                        result = await client.call_tool('apply_stream_profile', {'ticket': ticket, 'confirmed': True})
                        assert not result.is_error and result.structured_content['result']['outcome'] == 'applied'
                        assert fake_obs.video['outputWidth'] == 1920 and fake_obs.requests.count('SetVideoSettings') == 1
                        assert (await client.call_tool('apply_stream_profile', {'ticket': ticket, 'confirmed': True})).is_error
            asyncio.run(exercise())
        finally:
            service.terminate()
            stdout, stderr = service.communicate(timeout=10)
            if any(token in stdout + stderr for token in (read_token, write_token, *obs_tokens, *news_tokens, *lyric_tokens, *job_tokens, *track_tokens)):
                raise RuntimeError('Token appeared in service output.')
    print(json.dumps({'package_sha256': digest, 'disposable_data': True, 'packaged_agent_and_mcp': True,
                      'profile_create_validate_update_and_conflict': True, 'simulated_obs_video': args.simulate_obs_video,
                      'news_decision_and_stale_rejection': args.check_news_write, 'lyric_creation_edit_history_and_replay':args.check_lyric_write,
                      'job_queue_replay_and_cancel':args.check_job_write, 'model_and_terms_simulated':args.check_job_write, 'private_unix_socket': args.unix,
                      'track_review_and_approval':args.check_track_review,
                      'obs_started': False, 'system_installation': False}))


if __name__ == '__main__':
    main()
