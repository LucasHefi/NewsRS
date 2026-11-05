import asyncio
import base64
import json
from uuid import uuid4

import pytest

from newsrs.windows_audio_pipe_api import CHUNK_BYTES, PipeRequestError, _request, relay


def test_request_is_constrained_to_audio_operations():
    entry = str(uuid4())
    assert _request({'operation': 'audio', 'entry_id': entry})[2].endswith('/' + entry + '/audio')
    for value in [
        {'operation': 'other'}, {'operation': []}, {'operation': 'audio', 'entry_id': '../private'},
        {'operation': 'playlist', 'entry_id': entry}, {'operation': 'playlist', 'headers': {'host': 'evil'}},
        {'operation': 'playlist', 'headers': {'authorization': 'ok\r\nInjected: yes'}},
        {'operation': 'playlist', 'body': {}}, {'operation': 'lease_release', 'body': {'token': 'x' * 5000}},
    ]:
        with pytest.raises(PipeRequestError): _request(value)


def test_relay_scopes_audio_rules_and_playback_lease(tmp_path, monkeypatch):
    from test_job_queue import fixture_queue
    from test_playlist import make_track
    from newsrs.agent_audio_api import app

    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', 'a' * 43)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', 'p' * 43)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_TOKEN', 'b' * 43)
    try:
        track = make_track(tmp_path, queue, spec, 'pipe-test')
        assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved', 'expected_sequence':0}).status_code == 201
        added = client.post('/api/v1/playlist/entries', json={'artifact_id':track, 'expected_revision':0}).json()
        entry = added['entries'][0]['id']
        def call(operation, token, *, body=None, entry_id=None):
            message = {'operation':operation, 'headers':{'authorization':'Bearer ' + token}}
            if body is not None: message['body'] = body
            if entry_id is not None: message['entry_id'] = entry_id
            frames = []
            asyncio.run(relay(app, message, frames.append))
            assert frames[-1] == {'data':'', 'end':True}
            chunks = [base64.b64decode(frame['data'], validate=True) for frame in frames[1:-1]]
            assert all(len(chunk) <= CHUNK_BYTES for chunk in chunks)
            return frames[0], b''.join(chunks)
        header, data = call('audio', 'p' * 43, entry_id=entry)
        assert header['status'] == 403
        header, data = call('audio', 'a' * 43, entry_id=entry)
        assert header['status'] == 200 and data.startswith(b'RIFF')
        assert header['headers']['content-type'].startswith('audio/wav')
        head, empty = call('audio_head', 'a' * 43, entry_id=entry)
        assert head['status'] == 200 and empty == b'' and head['headers']['etag'] == header['headers']['etag']
        header, data = call('rules', 'p' * 43)
        assert header['status'] == 200 and isinstance(json.loads(data)['repeat'], bool)
        header, data = call('lease_acquire', 'b' * 43)
        assert header['status'] == 200
        token = json.loads(data)['token']
        assert call('lease_heartbeat', 'b' * 43, body={'token':token, 'entry_id':entry})[0]['status'] == 200
        assert call('lease_release', 'b' * 43, body={'token':token})[0]['status'] == 200
    finally:
        engine.dispose()
