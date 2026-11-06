import os
from pathlib import Path

import pytest

from isolated_obs_hls_relay import inner, run_obs, valid_segment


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
