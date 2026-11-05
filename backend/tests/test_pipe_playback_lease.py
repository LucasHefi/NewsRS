import importlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'newsrs'))
lease_module = importlib.import_module('sandbox_playback_lease')
PipePlaybackLease = lease_module.PipePlaybackLease
LeaseProblem = lease_module.LeaseProblem


class Client:
    def __init__(self):
        self.messages = []
        self.override = None

    def request(self, message, consume):
        self.messages.append(message)
        if self.override is not None:
            status, headers, raw = self.override
        else:
            result = {'valid_for_seconds': 20}
            if message['operation'] == 'lease_acquire': result['token'] = 'A' * 43
            raw = json.dumps(result).encode()
            status, headers = 200, {'content-type': 'application/json', 'content-length': str(len(raw))}
        consume(raw)
        return SimpleNamespace(status=status, headers=headers)


def test_pipe_lease_reuses_lifecycle_and_avoids_unnecessary_heartbeats():
    client = Client()
    lease = PipePlaybackLease(client, 'scope')
    lease.acquire()
    lease.report('entry')
    lease.report('entry')
    lease.report(None)
    lease.close()
    assert [message['operation'] for message in client.messages] == [
        'lease_acquire', 'lease_heartbeat', 'lease_heartbeat', 'lease_release']
    assert client.messages[1]['body'] == {'token': 'A' * 43, 'entry_id': 'entry'}
    assert lease.token is None


@pytest.mark.parametrize(('endpoint', 'header', 'kind'), [
    ('acquire', {}, 'busy'), ('heartbeat', {}, 'lost'),
    ('heartbeat', {'x-newsrs-playback-error': 'not_playable'}, 'not_playable')])
def test_conflicts_are_classified_for_the_live_player(endpoint, header, kind):
    client = Client()
    client.override = (409, header, b'')
    lease = PipePlaybackLease(client, 'scope')
    with pytest.raises(LeaseProblem) as error:
        lease._post(endpoint)
    assert error.value.kind == kind


def test_non_playable_track_clears_cached_heartbeat_and_can_retry():
    client = Client()
    lease = PipePlaybackLease(client, 'scope')
    lease.acquire()
    client.override = (409, {'x-newsrs-playback-error': 'not_playable'}, b'')
    with pytest.raises(LeaseProblem) as error:
        lease.report('entry')
    assert error.value.kind == 'not_playable'
    client.override = None
    lease.report('entry')
    assert [message['operation'] for message in client.messages].count('lease_heartbeat') == 2
    lease.close()


@pytest.mark.parametrize('raw,headers', [
    (b'{}', {'content-type': 'text/plain', 'content-length': '2'}),
    (b'{}', {'content-type': 'application/json', 'content-length': '3'}),
    (b'[]', {'content-type': 'application/json', 'content-length': '2'}),
    (b'x' * 4097, {'content-type': 'application/json', 'content-length': '4097'}),
])
def test_invalid_response_is_unavailable(raw, headers):
    client = Client()
    client.override = (200, headers, raw)
    with pytest.raises(LeaseProblem) as error:
        PipePlaybackLease(client, 'scope').acquire()
    assert error.value.kind == 'unavailable'
