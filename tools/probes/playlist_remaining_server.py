"""Serve a disposable three-track playlist; the middle file is missing."""
import hashlib
import json
import os
import socket
import sys
import tempfile
import wave
from pathlib import Path

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected disposable test data.')
data = Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-remaining-') or any(data.iterdir()):
    raise SystemExit('Expected an empty temporary fixture.')
os.environ['XDG_CONFIG_HOME'] = str(data / '.test-config')
os.environ['LOCALAPPDATA'] = str(data / '.test-config')
sys.path[:0] = [str(root / 'backend'), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn

web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', root / 'frontend/dist')).resolve(strict=True)
patch = MonkeyPatch()
_, engine, queue, spec, client, _, _, _, _ = fixture_queue(data, patch)
try:
    folder = data / 'music-artifacts'
    folder.mkdir(mode=0o700, exist_ok=True)
    identifiers = []
    for i in range(3):
        job, created = queue.enqueue(f'remaining-synthetic-{i}', spec)
        assert created
        lease = queue.claim()
        audio = folder / f'{job.id}.wav'
        frames = 48000 * 20
        with wave.open(str(audio), 'wb') as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000)
            out.writeframes(b'\0\0\0\0' * frames)
        raw = audio.read_bytes()
        queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                              {'bytes':len(raw), 'frames':frames, 'sample_rate':48000, 'channels':2, 'sample_width':2})
        assert client.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
        assert client.post('/api/v1/playlist/entries', json={'artifact_id':job.id,'expected_revision':i}).status_code == 201
        identifiers.append(job.id)
    (folder / f'{identifiers[1]}.wav').unlink()
    listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
    origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin = origin; mount_web(app, web)
    print(json.dumps({'url':origin, 'track_ids':identifiers}), flush=True)
    uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally:
    client.close(); engine.dispose(); patch.undo()
