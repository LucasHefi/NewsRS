"""Bounded synthetic relay and transport timing measurements."""
import http.client
import importlib.util
from pathlib import Path
import socket
import threading

import pytest


@pytest.fixture
def observer():
    path = Path(__file__).resolve().parents[2] / 'tools/probes/ts_timing_observer.py'
    spec = importlib.util.spec_from_file_location('newsrs_ts_timing_observer', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_relay_forwards_only_a_disposable_loopback_stream(observer, tmp_path):
    payload = b'\x47' + b'x' * (188 * 128 - 1)
    source = socket.socket(); source.bind(('127.0.0.1', 0)); source.listen(1); source.settimeout(5)
    def serve():
        connection, _ = source.accept()
        with connection:
            request = connection.recv(8192)
            assert request.startswith(b'GET /live/audio.ts HTTP/1.1\r\n')
            connection.sendall(b'HTTP/1.0 200 OK\r\nContent-Type: video/mp2t\r\nConnection: close\r\n\r\n' + payload)
        source.close()
    server = threading.Thread(target=serve); server.start()
    relay = observer.LoopbackRelay(source.getsockname()[1], tmp_path / 'test.ts'); relay.start()
    client = http.client.HTTPConnection('127.0.0.1', relay.port, timeout=5)
    client.request('GET', '/live/audio.ts')
    response = client.getresponse()
    assert response.status == 200 and response.read() == payload
    client.close(); relay.finish(); server.join(timeout=5)
    assert not server.is_alive() and (tmp_path / 'test.ts').read_bytes() == payload
    assert relay.sent_bytes == len(payload) and relay.chunks[-1]['end'] == len(payload)
    with pytest.raises(ValueError):
        observer.LoopbackRelay(1, tmp_path / 'test.ts')


def test_packet_analysis_keeps_pts_when_position_is_missing_and_detects_a_gap(observer):
    chunks = [{'start': i*188, 'end': (i+1)*188, 'monotonic_ns': 1_000_000_000 + i*21_333_333 + (150_000_000 if i >= 60 else 0)} for i in range(120)]
    packets = [{'pts_time': str(i*1024/48000), 'duration_time': str(1024/48000), 'pos': str(i*188)} for i in range(120)]
    packets[15].pop('pos')
    packets[80]['pts_time'] = str(80*1024/48000 + .1)
    result = observer.summarize_packets(packets, chunks, 1_000_000_000)
    assert result['packets_with_time'] == 120 and result['packets_without_arrival'] == 1
    assert len(result['pts_discontinuities_over_2ms']) == 2
    assert result['relay_gaps_at_least_100ms'][0]['gap_ms'] > 150
    assert result['relay_gaps_at_least_100ms'][0]['pts_before_seconds'] == pytest.approx(59 * 1024 / 48000, abs=1e-6)
    assert result['relay_gaps_at_least_100ms'][0]['pts_after_seconds'] == pytest.approx(60 * 1024 / 48000, abs=1e-6)
    assert result['relative_arrival_offset_max_ms'] > 100
    packets[30].pop('pts_time')
    with_missing_timestamp = observer.summarize_packets(packets, chunks, 1_000_000_000)
    assert with_missing_timestamp['packets_unusable'] == 1
    assert len(with_missing_timestamp['pts_discontinuities_over_2ms']) == 2
    with pytest.raises(ValueError, match='Too few'):
        observer.summarize_packets(packets[:3], chunks, 1_000_000_000)


def test_relay_discards_an_upstream_chunk_not_confirmed_sent(observer, tmp_path):
    class Done:
        def join(self, timeout): pass
        def is_alive(self): return False
    capture = tmp_path / 'test.ts'; capture.write_bytes(b'x' * (188 * 200))
    relay = object.__new__(observer.LoopbackRelay)
    relay.worker = Done(); relay.error = None; relay.capture = capture
    relay.sent_bytes = 188 * 150
    relay.chunks = [{'start': 0, 'end': 188 * 150, 'monotonic_ns': 1},
                    {'start': 188 * 150, 'end': 188 * 200, 'monotonic_ns': 2}]
    relay.finish()
    assert capture.stat().st_size == relay.sent_bytes
    assert relay.chunks == [{'start': 0, 'end': 188 * 150, 'monotonic_ns': 1}]
