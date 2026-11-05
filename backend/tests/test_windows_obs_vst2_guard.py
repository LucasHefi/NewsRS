import hashlib
import importlib.util
from pathlib import Path
import sys

import pytest


PROBES = Path(__file__).resolve().parents[2] / 'tools' / 'probes'


def load_probe(monkeypatch):
    monkeypatch.syspath_prepend(str(PROBES))
    spec = importlib.util.spec_from_file_location('windows_obs_vst2_probe', PROBES / 'windows_obs_vst2.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_requires_hosted_windows_runner(tmp_path, monkeypatch):
    probe = load_probe(monkeypatch)
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    monkeypatch.setattr(sys, 'argv', ['probe', str(tmp_path)])
    with pytest.raises(SystemExit, match='disposable GitHub-hosted Windows'):
        probe.main()
    assert not list(tmp_path.iterdir())


def test_missing_installed_product_fails_before_start(tmp_path, monkeypatch):
    probe = load_probe(monkeypatch)
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *a, **kw: pytest.fail('Application must not start'))
    with pytest.raises(RuntimeError, match='installer-created test launcher'):
        with probe.installed_product(tmp_path, tmp_path):
            pytest.fail('No client should be provided')


def test_only_retries_readiness_status_on_read_only_request(monkeypatch):
    probe = load_probe(monkeypatch)
    calls = []
    def fake_call(_sock, request):
        calls.append(request)
        if len(calls) < 3:
            raise probe.ObsRequestError(request, 207)
        return {'obsVersion': '33.0.1'}
    monkeypatch.setattr(probe, 'call', fake_call)
    monkeypatch.setattr(probe.time, 'sleep', lambda _n: None)
    assert probe.wait_until_ready(None) == {'obsVersion': '33.0.1'}
    assert calls == ['GetVersion'] * 3
    def reject(_sock, request):
        raise probe.ObsRequestError(request, 500)
    monkeypatch.setattr(probe, 'call', reject)
    with pytest.raises(probe.ObsRequestError):
        probe.wait_until_ready(None)


@pytest.mark.parametrize('failure', ['wrong_directory', 'wrong_plugin', 'wrong_bitcrusher', 'wrong_ffmpeg', 'missing_archive_verification'])
def test_stops_before_obs_on_unverified_test_inputs(tmp_path, monkeypatch, failure):
    probe = load_probe(monkeypatch)
    root = tmp_path / 'newsrs-obs-vst2'
    executable = root / 'obs/bin/64bit/obs64.exe'
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b'fake OBS')
    plugin = root / '3BandEQ-vst.dll'
    plugin.write_bytes(b'fake plugin')
    (root / 'MaBitcrush-vst.dll').write_bytes(b'fake bitcrusher')
    (root / 'ffmpeg.exe').write_bytes(b'fake ffmpeg')
    monkeypatch.setenv('RUNNER_TEMP', str(tmp_path))
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.setenv('RUNNER_ENVIRONMENT', 'github-hosted')
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(sys, 'argv', ['probe', str(tmp_path if failure == 'wrong_directory' else root)])
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *a, **kw: pytest.fail('OBS must not start'))
    if failure in ('wrong_bitcrusher', 'wrong_ffmpeg', 'missing_archive_verification'):
        monkeypatch.setattr(probe, 'PLUGIN_SHA', hashlib.sha256(b'fake plugin').hexdigest())
    if failure in ('wrong_ffmpeg', 'missing_archive_verification'):
        monkeypatch.setattr(probe, 'BITCRUSH_SHA', hashlib.sha256(b'fake bitcrusher').hexdigest())
    if failure == 'missing_archive_verification':
        monkeypatch.setattr(probe, 'FFMPEG_SHA', hashlib.sha256(b'fake ffmpeg').hexdigest())
    with pytest.raises((RuntimeError, FileNotFoundError)):
        probe.main()
    assert not (root / 'obs/portable_mode.txt').exists()
