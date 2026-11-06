import os
from pathlib import Path

import pytest

from isolated_obs_hls_relay import inner, run_obs, valid_segment, local_stream_experiment, app_control_experiment, controlled_child
from flatpak_obs_hls_smoke import generated_audio_experiment, OBS_EXPERIMENT


def test_relay_accepts_only_one_canonical_hls_segment(tmp_path):
    segment = '/hls/7/0/01234567-89ab-cdef-0123-456789abcdef.ts'
    assert valid_segment(segment)
    for value in ('http://127.0.0.1/secret', '/hls/../admin', segment + '?x=1', '/hls/index.m3u8', None):
        assert not valid_segment(value)
    with pytest.raises(ValueError):
        run_obs(80, '/admin', tmp_path / 'missing.wav')
    with pytest.raises(ValueError):
        run_obs(0, segment, tmp_path / 'missing.wav')


def test_inner_refuses_missing_socket_or_host_network(tmp_path):
    import socket
    path = tmp_path / 'test.sock'
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        with pytest.raises(RuntimeError, match='Private network'):
            inner(str(path), '/hls/1/0/01234567-89ab-cdef-0123-456789abcdef.ts',
                  os.stat('/proc/self/ns/net').st_ino, 12345)


def test_stream_fixture_is_explicitly_loopback_and_compiles():
    experiment = local_stream_experiment(generated_audio_experiment(OBS_EXPERIMENT, bytes(160000)))
    compile(experiment, '<isolated-test-stream>', 'exec')
    assert "rtmp://127.0.0.1:{receiver_port}/live" in experiment
    assert "newsrs-test" in experiment and "SetStreamServiceSettings" in experiment
    with pytest.raises(RuntimeError, match='fixture changed'):
        local_stream_experiment('invalid')


def test_app_control_fixture_uses_local_rendezvous_and_rejects_nonlocal_origin(tmp_path):
    experiment = app_control_experiment(local_stream_experiment(generated_audio_experiment(OBS_EXPERIMENT, bytes(160000))))
    compile(experiment, '<newsrs-obs-control>', 'exec')
    assert "await call('StartStream')" not in experiment and "await call('StopStream')" not in experiment
    assert "wait_marker('start.done')" in experiment and "wait_marker('stop.done')" in experiment
    with pytest.raises(ValueError, match='origin'):
        controlled_child([], experiment, tmp_path, 'https://outside.example')
