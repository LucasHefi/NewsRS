"""The bridge must not emit a dry or partial block on effect failure."""
from contextlib import contextmanager
import socket
import struct
import threading

import pytest

from newsrs import live_vst3_worker as worker
from newsrs.sandbox_live_vst3 import LiveEffectClient, LiveEffectError


@pytest.fixture
def pair(monkeypatch):
    closed = []

    @contextmanager
    def stage(host, plugin):
        assert (host, plugin) == ('host', 'plugin')
        try:
            yield {'host': 'staged-host', 'plugin': 'staged-plugin', 'signature': 'a' * 64}
        finally:
            closed.append('snapshot')

    class Effect:
        latency_frames = 513
        clipped_samples = 0

        def __init__(self, host, plugin, class_id, *, parameters):
            assert (host, plugin, class_id, parameters) == ('staged-host', 'staged-plugin', 'class', [])

        def __enter__(self): return self
        def __exit__(self, *_args): closed.append('effect')

        def process(self, data):
            samples = struct.unpack('<' + 'h' * (len(data) // 2), data)
            result = []
            for value in samples:
                doubled = value * 2
                if not -32768 <= doubled <= 32767:
                    self.clipped_samples += 1
                result.append(max(-32768, min(32767, doubled)))
            return struct.pack('<' + 'h' * len(result), *result)

    monkeypatch.setattr(worker, 'stage_vst3', stage)
    monkeypatch.setattr(worker, 'Vst3LivePCM', Effect)
    local, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    config = {'host_path': 'host', 'plugin_path': 'plugin', 'class_id': 'class',
              'snapshot_signature': 'a' * 64, 'parameters': []}
    thread = threading.Thread(target=worker.serve_live_vst3, args=(remote, config), daemon=True)
    thread.start()
    client = LiveEffectClient(local)
    try:
        yield client, thread, closed
    finally:
        client.abort()
        thread.join(timeout=2)
        assert not thread.is_alive()


def test_channel_applies_effect_and_starts_fresh_on_reconnect(pair):
    client, _, closed = pair
    client.begin()
    assert client.latency_frames == 513
    block = struct.pack('<hhhh', 1000, -1000, 20000, -20000)
    assert struct.unpack('<hhhh', client.process(block)) == (2000, -2000, 32767, -32768)
    assert client.clipped_samples == 2
    client.end()
    assert closed == ['effect', 'snapshot']
    client.begin()
    assert client.clipped_samples == 0
    assert client.process(struct.pack('<hh', 1, -1)) == struct.pack('<hh', 2, -2)
    client.end()
    assert closed == ['effect', 'snapshot', 'effect', 'snapshot']


def test_changed_snapshot_is_refused_and_never_starts_effect(monkeypatch):
    closed = []

    @contextmanager
    def stage(*_args):
        try: yield {'host': 'host', 'plugin': 'plugin', 'signature': 'b' * 64}
        finally: closed.append(True)

    monkeypatch.setattr(worker, 'stage_vst3', stage)
    monkeypatch.setattr(worker, 'Vst3LivePCM', lambda *_a, **_kw: pytest.fail('changed effect started'))
    local, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    config = {'host_path': 'host', 'plugin_path': 'plugin', 'snapshot_signature': 'a' * 64}
    thread = threading.Thread(target=worker.serve_live_vst3, args=(remote, config), daemon=True)
    thread.start()
    client = LiveEffectClient(local)
    with pytest.raises(LiveEffectError): client.begin()
    assert client.channel is None
    thread.join(timeout=2)
    assert not thread.is_alive() and closed == [True]


def test_malformed_response_closes_channel_and_never_returns_pcm():
    local, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    def bad_worker():
        assert remote.recv(100) == b'B'
        remote.send(b'B' + struct.pack('<I', 0))
        assert remote.recv(100) == b'P' + bytes(4)
        remote.send(b'P' + struct.pack('<Q', 0) + b'\x01')
        remote.close()
    thread = threading.Thread(target=bad_worker, daemon=True); thread.start()
    client = LiveEffectClient(local); client.begin()
    with pytest.raises(LiveEffectError): client.process(bytes(4))
    assert client.channel is None
    thread.join(timeout=2)
    assert not thread.is_alive()
