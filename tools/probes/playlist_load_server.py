"""Serve a disposable synthetic tone for a playback load probe."""
import hashlib
import math
import os
import struct
import json
import socket
import sys
import tempfile
import wave
from dataclasses import replace
from pathlib import Path

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected disposable test data.')
data = Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-remaining-') or any(data.iterdir()):
    raise SystemExit('Expected an empty temporary fixture.')
# Only the explicit private-PipeWire integration probe may supply a selected
# output. Other synthetic fixtures must not read the user's audio settings.
private_audio = os.environ.get('NEWSRS_TEST_PRIVATE_AUDIO') == '1'
if private_audio:
    config = Path(os.environ.get('XDG_CONFIG_HOME', '')).resolve()
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', '')).resolve()
    temporary = Path(tempfile.gettempdir()).resolve()
    if not config.is_relative_to(temporary) or not runtime.is_relative_to(temporary):
        raise SystemExit('Private audio requires temporary configuration and runtime.')
else:
    os.environ['XDG_CONFIG_HOME'] = str(data / '.test-config')
    os.environ['LOCALAPPDATA'] = str(data / '.test-config')
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', root / 'backend')).resolve(strict=True)
sys.path[:0] = [str(backend), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
from fastapi.responses import JSONResponse

audio_format = os.environ.get('NEWSRS_TEST_AUDIO_FORMAT', 'wav')
if audio_format not in ('wav', 'flac'):
    raise SystemExit('Expected synthetic WAV or FLAC.')
extra_entries = int(os.environ.get('NEWSRS_TEST_EXTRA_ENTRIES', '0'))
if not 0 <= extra_entries <= 60:
    raise SystemExit('Expected at most 60 additional synthetic entries.')
if os.environ.get('NEWSRS_TEST_FAIL_ENVELOPE') == '1':
    @app.middleware('http')
    async def test_envelope_failure(request, call_next):
        if request.url.path.startswith('/api/v1/playlist/entries/') and request.url.path.endswith('/envelope'):
            return JSONResponse({'detail': 'Synthetic envelope outage'}, status_code=503)
        return await call_next(request)

web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', root / 'frontend/dist')).resolve(strict=True)
patch = MonkeyPatch()
_, engine, queue, spec, client, _, _, _, _ = fixture_queue(data, patch)
try:
    folder = data / 'music-artifacts'
    folder.mkdir(mode=0o700, exist_ok=True)
    identifiers = []
    for i in range(1 + extra_entries):
        entry_format = audio_format if i == 0 else 'wav'
        job, created = queue.enqueue(f'remaining-synthetic-{i}', replace(spec, audio_format=entry_format))
        assert created
        lease = queue.claim()
        audio = data / 'synthetic-input.wav' if entry_format == 'flac' else folder / f'{job.id}.wav'
        frames = 48000 * (150 if i == 0 else 1)
        with wave.open(str(audio), 'wb') as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000)
            # Repeating synthetic envelope has quiet and loud passages for visual inspection.
            for part in range(frames // 24000):
                amplitude = 1500 + int(14500 * (0.5 + 0.5 * math.sin(part * 0.31)) ** 2)
                cycle = b''.join(struct.pack('<hh', *(int(amplitude * math.sin(2 * math.pi * 1000 * n / 48000)),) * 2) for n in range(48))
                out.writeframes(cycle * 500)
        if entry_format == 'flac':
            from newsrs.music_supervisor import _publish
            _publish(queue, job.id, lease.token, audio, folder, audio_format='flac')
            audio.unlink()
        else:
            raw = audio.read_bytes()
            queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                                  {'bytes':len(raw), 'frames':frames, 'sample_rate':48000, 'channels':2, 'sample_width':2})
        assert client.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
        assert client.post('/api/v1/playlist/entries', json={'artifact_id':job.id,'expected_revision':i}).status_code == 201
        identifiers.append(job.id)
    listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
    origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin = origin; mount_web(app, web)
    print(json.dumps({'url':origin, 'track_ids':identifiers}), flush=True)
    uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally:
    client.close(); engine.dispose(); patch.undo()
