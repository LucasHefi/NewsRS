import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.fixture
def builder(monkeypatch):
    tools_dir = Path(__file__).resolve().parents[2] / 'tools'
    monkeypatch.syspath_prepend(str(tools_dir))
    spec = importlib.util.spec_from_file_location('newsrs_flatpak_builder', tools_dir / 'build_linux_flatpak.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(sys.platform != 'linux' or sys.version_info[:2] != (3, 14),
                    reason='The prototype builder requires Linux and Python 3.14')
def test_existing_bundle_is_never_overwritten(builder, tmp_path, monkeypatch):
    wheels = tmp_path / 'wheels'
    wheels.mkdir()
    output = tmp_path / 'existing.flatpak'
    output.write_bytes(b'leave intact')
    monkeypatch.setattr(builder.os, 'uname', lambda: type('Uname', (), {'machine': 'x86_64'})())
    monkeypatch.setattr(builder.subprocess, 'run', lambda *args, **kwargs: pytest.fail('Unexpected process started'))
    with pytest.raises(ValueError, match='Výstup už existuje'):
        builder.build(wheels, output)
    assert output.read_bytes() == b'leave intact'


def test_probe_requires_explicit_gpu_opt_in(tmp_path):
    probe = Path(__file__).resolve().parents[2] / 'tools/probes/flatpak_bundle_gpu.py'
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, str(probe), '--bundle', str(tmp_path / 'missing.flatpak'),
                             '--bundle-sha256', '0' * 64, '--deb', str(tmp_path / 'missing.deb'),
                             '--deb-sha256', '0' * 64], capture_output=True, text=True, timeout=10,
                            env={'PYTHONPATH': str(backend), 'PATH': '/usr/bin:/bin'})
    assert result.returncode != 0
    assert '--run-synthetic-gpu' in result.stderr
    assert not list(tmp_path.iterdir())
