"""The real-OBS probe must fail closed before its opt-in and isolation checks."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture
def probe(monkeypatch):
    path = Path(__file__).resolve().parents[2] / 'tools/probes/flatpak_obs_hls_smoke.py'
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location('newsrs_flatpak_obs_hls_probe', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('enabled', [False, True])
def test_no_process_before_opt_in_and_correct_bundle_hash(probe, tmp_path, monkeypatch, enabled):
    bundle = tmp_path / 'bundle.flatpak'
    bundle.write_bytes(b'unapproved')
    args = ['probe', '--bundle', str(bundle), '--expected-sha256', '0' * 64]
    if enabled:
        args.append('--run-synthetic-recording')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_inner_refuses_missing_or_same_network_before_process(probe, monkeypatch):
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(RuntimeError, match='guard'):
        probe.inner(SimpleNamespace(guard_port=0, parent_net=0))
    with pytest.raises(RuntimeError, match='namespace'):
        probe.inner(SimpleNamespace(guard_port=1234, parent_net=probe.os.stat('/proc/self/ns/net').st_ino))


@pytest.mark.parametrize('flags', [
    ['--manual-skip'],
    ['--manual-skip', '--live-audio', '--repeat'],
    ['--manual-skip', '--live-audio', '--skip'],
    ['--manual-skip', '--live-audio', '--edit'],
    ['--manual-skip', '--live-audio', '--visual'],
])
def test_manual_skip_requires_an_isolated_live_audio_scenario(probe, tmp_path, monkeypatch, flags):
    bundle = tmp_path / 'bundle.flatpak'
    bundle.write_bytes(b'test')
    monkeypatch.setattr(sys, 'argv', ['probe', '--bundle', str(bundle), '--expected-sha256', '0' * 64,
                                    '--run-synthetic-recording', *flags])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.arguments()
    assert error.value.code == 2
