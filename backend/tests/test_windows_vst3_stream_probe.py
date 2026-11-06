import importlib.util
from pathlib import Path
import struct

import pytest


@pytest.fixture
def probe():
    path = Path(__file__).resolve().parents[2] / 'tools/probes/windows_vst3/appcontainer_stream.py'
    spec = importlib.util.spec_from_file_location('newsrs_windows_vst3_stream_probe', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def test_synthetic_blocks_are_complete_and_terminated(probe):
    chunk = struct.pack('<I', 512) + bytes(512 * 8)
    assert probe.blocks(chunk * 8 + bytes(4)) == [chunk] * 8
    for invalid in (b'', bytes(4), chunk, chunk + b'\0', chunk + bytes(4) + b'x',
                    struct.pack('<I', 513) + bytes(513 * 8) + bytes(4), chunk[:-1]):
        with pytest.raises(ValueError):
            probe.blocks(invalid)


def test_stream_probe_refuses_non_windows_before_start(probe, monkeypatch, tmp_path):
    monkeypatch.setattr(probe.sys, 'platform', 'linux')
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(RuntimeError, match='disposable hosted Windows'):
        probe.exercise(tmp_path, tmp_path, tmp_path, 1, tmp_path, tmp_path, tmp_path/'out', '--realtime=x', b'', b'')
