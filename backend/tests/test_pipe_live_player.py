import asyncio
import base64
import http.client
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'newsrs'))
from sandbox_hls_bridge import BridgeError, HlsServer, request_pipe_agent
from newsrs.windows_audio_pipe_api import relay
from test_job_queue import fixture_queue
from test_playlist import make_track


class InProcessPipe:
    def __init__(self, app):
        self.app = app
        self.operations = []

    def request(self, message, consume):
        self.operations.append((message['operation'], message.get('entry_id')))
        frames = []
        asyncio.run(relay(self.app, message, frames.append))
        for frame in frames[1:-1]:
            consume(base64.b64decode(frame['data'], validate=True))
        return SimpleNamespace(**frames[0])


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Uses a disposable executable as encoder')
def test_live_player_consumes_two_tracks_via_pipe_adapter(tmp_path, monkeypatch):
    from newsrs.agent_audio_api import app

    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    for name, value in [('AUDIO', 'a'), ('PLAYLIST', 'p'), ('PLAYBACK', 'b')]:
        monkeypatch.setenv('NEWSRS_AGENT_' + name + '_TOKEN', value * 43)
    encoder = tmp_path / 'encoder'
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile b := os.read(0,4096): os.write(1,b)\n')
    encoder.chmod(0o700)
    server = None
    connection = None
    try:
        entries = []
        for revision in range(2):
            track = make_track(tmp_path, queue, spec, 'pipe-live-' + str(revision))
            assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
            response = client.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': revision})
            assert response.status_code == 201
            entries.append(response.json()['entries'][-1]['id'])
        pipe = InProcessPipe(app)
        server = HlsServer(0, None, 'a' * 43, 'p' * 43, encoder, playback_token='b' * 43)
        server.pipe_client = pipe
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        connection.request('GET', '/live/audio.ts')
        response = connection.getresponse()
        assert response.status == 200
        assert response.read(800) == b'\1\0\1\0' * 200
        assert [entry for operation, entry in pipe.operations if operation == 'audio'] == entries
        assert ('lease_acquire', None) in pipe.operations
        assert ('lease_heartbeat', None) in pipe.operations
    finally:
        if connection is not None: connection.close()
        if server is not None:
            server.stopping.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        engine.dispose()


def test_pipe_transport_refuses_unexpected_paths():
    with pytest.raises(BridgeError):
        request_pipe_agent(None, '/api/v1/other', 'token')
