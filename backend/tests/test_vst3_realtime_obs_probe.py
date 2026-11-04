"""The OBS experiment must reject unapproved or changed test inputs."""
import hashlib
import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize('enabled,wrong', [(False, None), (True, 'bundle'), (True, 'plugin'), (True, 'loader')])
def test_obs_probe_checks_opt_in_and_hashes_before_process(tmp_path, monkeypatch, enabled, wrong):
    probes = Path(__file__).resolve().parents[2] / 'tools/probes'
    monkeypatch.syspath_prepend(str(probes))
    spec = importlib.util.spec_from_file_location('newsrs_vst3_obs_probe', probes / 'vst3_realtime_obs.py')
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    bundle = tmp_path / 'fixture.flatpak'; bundle.write_bytes(b'bundle')
    host = tmp_path / 'host'; host.write_bytes(b'host')
    plugin = tmp_path / 'Fixture.vst3'; binary = plugin / 'Contents/x86_64-linux/Fixture.so'
    binary.parent.mkdir(parents=True); binary.write_bytes(b'plugin')
    runtime = tmp_path / 'runtime'
    ffmpeg = runtime / 'bin/ffmpeg'; ffmpeg.parent.mkdir(parents=True); ffmpeg.write_bytes(b'ffmpeg')
    loader = runtime / 'lib/x86_64-linux-gnu/ld-linux-x86-64.so.2'
    loader.parent.mkdir(parents=True); loader.write_bytes(b'loader')
    def digest(value): return hashlib.sha256(value.encode()).hexdigest()
    def h(name): return '0' * 64 if wrong == name else digest(name)
    args = ['probe', '--bundle', str(bundle), '--bundle-sha256', h('bundle'), '--host', str(host),
            '--host-sha256', h('host'), '--plugin', str(plugin), '--plugin-sha256', h('plugin'),
            '--runtime', str(runtime), '--ffmpeg-sha256', h('ffmpeg'), '--loader-sha256', h('loader'),
            '--mode', 'effect']
    if enabled: args.append('--run-synthetic-obs')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_kw: pytest.fail('Unexpected child process'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_relay_close_stops_only_its_owned_child_processes(tmp_path, monkeypatch):
    probes = Path(__file__).resolve().parents[2] / 'tools/probes'
    monkeypatch.syspath_prepend(str(probes))
    from vst3_effect_relay import EffectRelay
    relay = EffectRelay(12345, tmp_path / 'synthetic.ts', host=tmp_path / 'host', plugin=tmp_path / 'plugin',
                        ffmpeg_prefix=[], enabled=False)
    children = [subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']) for _ in range(2)]
    try:
        relay.decoder, relay.encoder = children
        relay.close()
        assert all(child.poll() is not None for child in children)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill(); child.wait(timeout=5)
