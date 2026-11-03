import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


path = Path(__file__).resolve().parents[2] / 'tools' / 'probes' / 'flatpak_worker_compat.py'
spec = importlib.util.spec_from_file_location('flatpak_worker_compat', path)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_probe_requires_explicit_run(monkeypatch):
    monkeypatch.setattr(probe.sys, 'argv', ['probe'])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *a, **kw: pytest.fail('must not launch'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2


def test_probe_starts_only_restricted_python_and_disposable_true(monkeypatch, capsys):
    monkeypatch.setattr(probe.sys, 'argv', ['probe', '--run'])
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            assert command[-1] == '/usr/bin/true'
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        assert command[:2] == ['flatpak', 'run']
        assert {'--sandbox', '--no-session-bus', '--unshare=network', '--nodevice=all', '--device=dri',
                '--command=python3'} <= set(command)
        assert all(not option.startswith('--socket=') and option != '--share=network' for option in command)
        assert all(option.endswith(':ro') for option in command if option.startswith('--filesystem='))
        assert command[command.index('--command=python3') + 1] == 'com.obsproject.Studio'
        assert "import_module('newsrs.music_daemon')" in command[-2]
        return SimpleNamespace(returncode=0, stdout=json.dumps({'nvml': 'ok'}), stderr='')
    monkeypatch.setattr(probe.subprocess, 'run', run)
    assert probe.main() == 0
    assert len(calls) == 2 and json.loads(capsys.readouterr().out)['host_bwrap_exit'] == 0
