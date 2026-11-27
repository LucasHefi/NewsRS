from contextlib import contextmanager
from hashlib import sha256
import sys
from threading import Event
import time
from uuid import uuid4
import wave

from fastapi.testclient import TestClient
import pytest

from newsrs import linux_playlist_output
from newsrs.main import app
from test_job_queue import fixture_queue

pytestmark = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux PCM transport')
ROUTE = '/api/v1/linux-audio-output/playlist'


@pytest.fixture
def prepared_device(tmp_path, monkeypatch):
    _, engine, queue, spec, setup, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('linux-playlist-test', spec)
    lease = queue.claim()
    folder = tmp_path / 'music-artifacts'
    folder.mkdir(mode=0o700)
    path = folder / f'{job.id}.wav'
    frames = 48000
    with wave.open(str(path), 'wb') as output:
        output.setparams((2, 2, 48000, frames, 'NONE', 'not compressed'))
        output.writeframes(b'\1\0\1\0' * frames)
    payload = path.read_bytes()
    queue.finish_artifact(job.id, lease.token, sha256(payload).hexdigest(),
                          {'bytes': len(payload), 'frames': frames, 'sample_rate': 48000,
                           'sample_width': 2, 'channels': 2})
    assert setup.post(f'/api/v1/tracks/{job.id}/decisions',
                      json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    entry = setup.post('/api/v1/playlist/entries', json={'artifact_id': job.id, 'expected_revision': 0}).json()
    assert entry['entries'][0]['artifact_id'] == job.id
    entry_id = entry['entries'][0]['id']
    assert linux_playlist_output.track_run is None or linux_playlist_output.track_run.done.is_set()
    monkeypatch.setattr(linux_playlist_output, 'track_run', None)
    ready = Event()
    written = []

    class Device:
        def write(self, pcm):
            written.append(len(pcm))
            ready.set()
            # Slow enough to change approval or release the lease while this
            # song is active, independent of the machine's audio devices.
            time.sleep(.02)

        def played_seconds(self):
            return sum(written) / (4 * 48000)

        def drain(self, *, cancelled):
            pass

    @contextmanager
    def device(*, expected):
        assert expected == 'test_sink'
        yield Device()

    monkeypatch.setattr(linux_playlist_output, 'open_selected_output', device)
    with TestClient(app, client=('127.0.0.1', 12345)) as client:
        try:
            yield client, entry_id, job.id, ready, written
        finally:
            active = linux_playlist_output.track_run
            if active is not None:
                active.cancel.set()
                assert active.done.wait(3)
            setup.close()
            engine.dispose()


def run_details(token):
    return {'token': token, 'run_id': str(uuid4())}


def start(client, owner, entry):
    return client.post(ROUTE + '/start', json={**owner, 'entry_id': entry, 'device': 'test_sink', 'position': .1})


def test_device_playback_uses_existing_lease_and_stops_after_release(prepared_device):
    client, entry, _, ready, written = prepared_device
    assert start(client, run_details('a' * 43), entry).status_code == 409
    token = client.post('/api/v1/playback/lease/acquire').json()['token']
    owner = run_details(token)
    assert start(client, owner, entry).status_code == 200
    assert ready.wait(2)
    assert start(client, owner, entry).status_code == 200
    assert start(client, run_details(token), entry).status_code == 409
    assert client.post('/api/v1/playback/lease/acquire').status_code == 409
    assert client.post(ROUTE + '/status', json={**owner, 'token': 'a' * 43}).status_code == 404
    assert client.post('/api/v1/playback/lease/release', json={'token': token}).json()['released']
    run = linux_playlist_output.track_run
    assert run.done.wait(2)
    state = client.post(ROUTE + '/status', json=owner).json()
    assert state['phase'] == 'error'
    assert .1 <= state['position'] < 1
    assert 0 < sum(written) < 48000 * 4


def test_device_playback_stops_when_approval_is_revoked(prepared_device):
    client, entry, track, ready, written = prepared_device
    owner = run_details(client.post('/api/v1/playback/lease/acquire').json()['token'])
    assert start(client, owner, entry).status_code == 200
    assert ready.wait(2)
    assert client.post(f'/api/v1/tracks/{track}/decisions',
                       json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
    assert linux_playlist_output.track_run.done.wait(2)
    assert client.post(ROUTE + '/status', json=owner).json()['phase'] == 'invalid'
    assert 0 < sum(written) < 48000 * 4
