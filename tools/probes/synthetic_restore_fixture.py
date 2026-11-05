"""Populate only a disposable test database with one track and one image."""
from datetime import datetime, timezone
import hashlib
import math
import os
from pathlib import Path
import sys
import struct
import tempfile
from uuid import uuid4
import wave
import zlib


def populate(root: Path, *, audio_seconds: int = 6, intro_seconds: int = 0) -> dict:
    if type(audio_seconds) is not int or not 6 <= audio_seconds <= 30:
        raise ValueError('Synthetic audio duration must be between 6 and 30 seconds')
    if type(intro_seconds) is not int or not 0 <= intro_seconds <= audio_seconds - 1:
        raise ValueError('Synthetic intro duration is invalid')
    root = root.resolve(strict=True)
    allowed = Path(os.environ['RUNNER_TEMP'] if sys.platform == 'win32' else tempfile.gettempdir()).resolve(strict=True)
    if not root.is_relative_to(allowed) or root == allowed:
        raise ValueError('Fixture must be below a temporary directory')
    if sys.platform == 'win32' and (os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise ValueError('Windows fixture requires a disposable hosted runner')
    os.environ['NEWSRS_DATA_DIR'] = str(root)
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue, JobSpec
    from newsrs.main import app
    from newsrs.models import VisualAsset
    from newsrs.rss_fetch import FeedResponse
    import newsrs.refresh as refresh

    client = TestClient(app)
    engine = create_sqlite_engine(root/'newsrs.sqlite3')
    old_fetch = refresh.fetch_feed
    try:
        def post(path, body=None):
            response = client.post(path, json=body) if body is not None else client.post(path)
            response.raise_for_status()
            return response.json()
        feed = post('/api/v1/feeds', {'title': 'Synteticky hudebni zdroj', 'url': 'https://example.org/music.xml'})
        xml = b'<rss><channel><item><guid>fixture-1</guid><title>Fiktivni zprava</title></item></channel></rss>'
        refresh.fetch_feed = lambda url, **_kw: FeedResponse(200, xml, None, None, url)
        post(f"/api/v1/feeds/{feed['id']}/refresh")
        response = client.get('/api/v1/articles'); response.raise_for_status()
        article = response.json()[0]
        post(f"/api/v1/articles/{article['id']}/decision", {'decision': 'selected'})
        lyric = post('/api/v1/lyrics', {'article_id': article['id'], 'article_revision_id': article['current_revision_id'],
                                        'title': 'Fiktivni pisen', 'body': 'Fiktivni sloka'})
        lyric = post(f"/api/v1/lyrics/{lyric['id']}/approval", {'expected_revision_id': lyric['current']['id']})
        queue = JobQueue(engine)
        spec = JobSpec(lyric['current']['id'], 'yue2', 'model', 10, 42)
        job, _ = queue.enqueue('restore-media-track', spec)
        lease = queue.claim()
        if not lease or lease.job.id != job.id:
            raise RuntimeError('Could not claim synthetic track job')
        music = root/'music-artifacts'
        if sys.platform == 'win32':
            from newsrs.windows_files import create_private_directory, hold_directory
            with hold_directory(root): create_private_directory(music)
        else:
            music.mkdir(mode=0o700, exist_ok=True)
        audio = music/f'{job.id}.wav'
        frames = audio_seconds * 48000
        with wave.open(str(audio), 'wb') as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000)
            out.writeframes(b''.join(struct.pack('<hh', *(int(6000 * math.sin(2 * math.pi * frequency * i / 48000))
                for frequency in ((880, 990) if i < intro_seconds * 48000 else (440, 660)))) for i in range(frames)))
        audio_bytes = audio.read_bytes()
        queue.finish_artifact(job.id, lease.token, hashlib.sha256(audio_bytes).hexdigest(),
                              {'bytes': len(audio_bytes), 'frames': frames, 'sample_rate': 48000, 'channels': 2, 'sample_width': 2})
        running, _ = queue.enqueue('restore-media-running', spec)
        active = queue.claim()
        if not active or active.job.id != running.id: raise RuntimeError('Could not claim synthetic running job')
        queued, _ = queue.enqueue('restore-media-queued', spec)
        image_id = str(uuid4())
        def png_chunk(kind, data):
            return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
        image_bytes = (b'\x89PNG\r\n\x1a\n' + png_chunk(b'IHDR', struct.pack('!IIBBBBB', 1, 1, 8, 6, 0, 0, 0))
                       + png_chunk(b'IDAT', zlib.compress(b'\x00\xe0\x20\x20\xff')) + png_chunk(b'IEND', b''))
        visuals = root/'visual-assets'
        if sys.platform == 'win32':
            from newsrs.windows_files import create_private_directory, hold_directory, require_private_directory_acl
            with hold_directory(root):
                try: create_private_directory(visuals)
                except FileExistsError: pass
                require_private_directory_acl(visuals)
        else:
            visuals.mkdir(mode=0o700, exist_ok=True)
        (visuals/f'{image_id}.bin').write_bytes(image_bytes)
        with Session(engine) as session:
            session.add(VisualAsset(id=image_id, title='Fiktivni obrazek', media_type='image/png',
                                    size_bytes=len(image_bytes), sha256=hashlib.sha256(image_bytes).hexdigest(),
                                    created_at=datetime.now(timezone.utc).isoformat()))
            session.commit()
        return {'audio_id': job.id, 'audio': audio_bytes, 'image_id': image_id, 'image': image_bytes,
                'running_id': running.id, 'queued_id': queued.id}
    finally:
        refresh.fetch_feed = old_fetch
        client.close()
        engine.dispose()
