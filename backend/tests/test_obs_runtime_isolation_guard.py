"""Guard tests cannot launch OBS: subprocess creation is replaced unconditionally."""
import importlib.util
from pathlib import Path
import subprocess

import pytest

PROBE = Path(__file__).resolve().parents[2] / 'tools/probes/obs_runtime_isolation.py'
spec = importlib.util.spec_from_file_location('newsrs_obs_runtime_isolation_probe', PROBE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def forbid_process(*_args, **_kwargs):
    raise AssertionError('A failed isolation check attempted to launch a process')


@pytest.mark.parametrize('script', [probe.VERSION, probe.SMOKE])
@pytest.mark.parametrize('failed_field', list(probe.EXPECTED))
def test_obs_cannot_launch_when_any_isolation_check_fails(monkeypatch, script, failed_field):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setattr(subprocess, 'run', forbid_process)
    monkeypatch.delenv('RUN_NEWSRS_INTEGRATION', raising=False)
    result = dict(probe.EXPECTED)
    result[failed_field] = None
    with pytest.raises(SystemExit, match='Isolation failed'):
        exec(script, {'result': result, 'EXPECTED': probe.EXPECTED})


@pytest.mark.parametrize('field', ['backend_exists', 'packages_exist', 'visual_exists',
                                   'backend_writable', 'packages_writable', 'visual_writable'])
def test_integration_requires_all_read_only_mount_checks(monkeypatch, field):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_INTEGRATION', '1')
    result = dict(probe.EXPECTED, backend_exists=True, packages_exist=True, visual_exists=True,
                  backend_writable=False, packages_writable=False, visual_writable=False)
    result.pop(field)
    with pytest.raises(SystemExit, match='Read-only application mounts failed'):
        exec(probe.SMOKE, {'result':result, 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})
