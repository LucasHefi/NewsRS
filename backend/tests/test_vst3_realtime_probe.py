"""The realtime probe must not start processes without explicit approval."""
import hashlib
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.mark.parametrize('enable,host_hash,plugin_hash', [(False, True, True), (True, False, True), (True, True, False)])
def test_probe_refuses_unapproved_or_changed_inputs(tmp_path, monkeypatch, enable, host_hash, plugin_hash):
    path = Path(__file__).resolve().parents[2] / 'tools/probes/vst3_realtime_smoke.py'
    spec = importlib.util.spec_from_file_location('newsrs_vst3_realtime_probe', path)
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    sdk = tmp_path / 'sdk'; sdk.mkdir()
    host = tmp_path / 'host'; host.write_bytes(b'host')
    plugin = tmp_path / 'Fixture.vst3'
    binary = plugin / 'Contents/x86_64-linux/Fixture.so'
    binary.parent.mkdir(parents=True); binary.write_bytes(b'plugin')
    digest = lambda value: hashlib.sha256(value).hexdigest()
    args = ['probe', '--sdk-dir', str(sdk), '--host', str(host), '--plugin', str(plugin),
            '--host-sha256', digest(b'host') if host_hash else '0' * 64,
            '--plugin-sha256', digest(b'plugin') if plugin_hash else '0' * 64]
    if enable: args.append('--run-synthetic-vst3')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_kw: pytest.fail('Unexpected child process'))
    monkeypatch.setattr(probe, 'isolation_negative_control', lambda *_a, **_kw: pytest.fail('Unexpected child process'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
