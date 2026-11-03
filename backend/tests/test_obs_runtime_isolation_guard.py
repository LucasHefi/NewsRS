"""Guard tests cannot launch OBS: subprocess creation is replaced unconditionally."""
import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest

PROBE = Path(__file__).resolve().parents[2] / 'tools/probes/obs_runtime_isolation.py'
spec = importlib.util.spec_from_file_location('newsrs_obs_runtime_isolation_probe', PROBE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def forbid_process(*_args, **_kwargs):
    raise AssertionError('A failed isolation check attempted to launch a process')


@pytest.mark.parametrize('files_expected,writable', [(None, False), (False, False), (True, None), (True, True)])
def test_pipeline_snapshot_requires_expected_read_only_files_before_obs(monkeypatch, files_expected, writable):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setattr(subprocess, 'run', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_PIPELINE', '1')
    result = dict(probe.EXPECTED, pipeline_files_expected=files_expected, pipeline_writable=writable)
    with pytest.raises(SystemExit, match='Pipeline snapshot must be read-only'):
        exec(probe.SMOKE, {'result':result, 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


def test_pipeline_snapshot_rejects_symbolic_link_before_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setattr(subprocess, 'run', forbid_process)
    monkeypatch.setattr(probe.tempfile, 'gettempdir', lambda: str(tmp_path))
    root = tmp_path / 'newsrs-rss-music-test' / 'snapshot'
    root.mkdir(parents=True)
    (root / 'meta.json').write_text('{}')
    (root / 'newsrs.sqlite3').write_bytes(b'database')
    (root / 'audio.wav').symlink_to(root / 'newsrs.sqlite3')
    monkeypatch.setattr(sys, 'argv', [str(PROBE), '--obs-av-pipeline', str(root)])
    with pytest.raises(ValueError, match='Unsafe snapshot file'):
        probe.main()


@pytest.mark.parametrize('field', ['backend_exists','packages_exist','backend_writable','packages_writable'])
def test_broker_requires_verified_read_only_mounts_before_obs(monkeypatch, field):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setattr(subprocess, 'run', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_BROKER', '1')
    result = dict(probe.EXPECTED, backend_exists=True, packages_exist=True,
                  backend_writable=False, packages_writable=False)
    result[field] = not result[field]
    with pytest.raises(SystemExit, match='Read-only broker mounts failed'):
        exec(probe.SMOKE, {'result':result, 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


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


@pytest.mark.parametrize('integration,software', [(None, None), ('1', None), (None, '1')])
def test_audio_requires_isolated_software_integration(monkeypatch, integration, software):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setattr(subprocess, 'run', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_AUDIO', '1')
    for key, value in [('RUN_NEWSRS_INTEGRATION', integration), ('RUN_BROWSER_SOFTWARE', software)]:
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit, match='Audio requires isolated software integration'):
        exec(probe.SMOKE, {'result':dict(probe.EXPECTED), 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


@pytest.mark.parametrize('field', list(probe.EXPECTED))
def test_audio_cannot_run_when_any_isolation_check_fails(monkeypatch, field):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setattr(subprocess, 'run', forbid_process)
    for key in ('RUN_NEWSRS_AUDIO', 'RUN_NEWSRS_INTEGRATION', 'RUN_BROWSER_SOFTWARE'):
        monkeypatch.setenv(key, '1')
    result = dict(probe.EXPECTED)
    result[field] = None
    with pytest.raises(SystemExit, match='Isolation failed'):
        exec(probe.SMOKE, {'result':result, 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


def test_playlist_mode_requires_audio_isolation(monkeypatch):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_AUDIO_PLAYLIST', '1')
    monkeypatch.delenv('RUN_NEWSRS_AUDIO', raising=False)
    with pytest.raises(SystemExit, match='Playlist requires isolated audio'):
        exec(probe.SMOKE, {'result':dict(probe.EXPECTED), 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


def test_segments_require_playlist_isolation(monkeypatch):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_AUDIO_HLS_TS', '1')
    monkeypatch.delenv('RUN_NEWSRS_AUDIO_PLAYLIST', raising=False)
    with pytest.raises(SystemExit, match='Segments require isolated playlist'):
        exec(probe.SMOKE, {'result':dict(probe.EXPECTED), 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


def test_revocation_requires_segment_isolation(monkeypatch):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_AUDIO_REVOKE', '1')
    monkeypatch.delenv('RUN_NEWSRS_AUDIO_HLS_TS', raising=False)
    with pytest.raises(SystemExit, match='Revocation requires isolated segments'):
        exec(probe.SMOKE, {'result':dict(probe.EXPECTED), 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


def test_product_bridge_requires_segment_isolation(monkeypatch):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_AUDIO_PRODUCT', '1')
    monkeypatch.delenv('RUN_NEWSRS_AUDIO_HLS_TS', raising=False)
    with pytest.raises(SystemExit, match='Product bridge requires isolated segments'):
        exec(probe.SMOKE, {'result':dict(probe.EXPECTED), 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


def test_managed_bridge_requires_product_isolation(monkeypatch):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_AUDIO_MANAGED', '1')
    monkeypatch.delenv('RUN_NEWSRS_AUDIO_PRODUCT', raising=False)
    with pytest.raises(SystemExit, match='Managed bridge requires isolated product mode'):
        exec(probe.SMOKE, {'result':dict(probe.EXPECTED), 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


@pytest.mark.parametrize('audio,mounts', [(None, True), ('1', None), ('1', False)])
def test_vst_requires_verified_read_only_files_and_audio_isolation(monkeypatch, audio, mounts):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_VST', '1')
    if audio is None:
        monkeypatch.delenv('RUN_NEWSRS_AUDIO', raising=False)
    else:
        monkeypatch.setenv('RUN_NEWSRS_AUDIO', audio)
    result = dict(probe.EXPECTED)
    if mounts is not None:
        result['vst_mounts_valid'] = mounts
    with pytest.raises(SystemExit, match='VST requires verified read-only test files'):
        exec(probe.SMOKE, {'result':result, 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


@pytest.mark.parametrize('bridge,audio,mounts', [(None, None, True), ('1', '1', True), ('1', None, None), ('1', None, False)])
def test_vst_dialog_requires_verified_mounts_and_private_bridge_before_launch(monkeypatch, bridge, audio, mounts):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_DIRECT_VST_DIALOG', '1')
    for name, value in [('RUN_NEWSRS_DIRECT_BRIDGE', bridge), ('RUN_NEWSRS_AUDIO', audio)]:
        if value is None: monkeypatch.delenv(name, raising=False)
        else: monkeypatch.setenv(name, value)
    result = dict(probe.EXPECTED)
    if mounts is not None: result['vst_mounts_valid'] = mounts
    with pytest.raises(SystemExit, match='VST dialog requires verified read-only test files'):
        exec(probe.SMOKE, {'result':result, 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


def test_vst_fixture_rejects_changed_binary_and_symlink(tmp_path, monkeypatch):
    source = tmp_path / 'source'; source.mkdir()
    target = tmp_path / 'target'; target.mkdir()
    monkeypatch.setattr(probe, 'VST_FIXTURE_SOURCE', source)
    first = source / 'compressor-stereo.so'
    first.write_bytes(b'not-the-verified-plugin')
    with pytest.raises(RuntimeError, match='hash mismatch'):
        probe.prepare_vst_fixture(target)
    (target / 'vst-fixture').rmdir()
    first.unlink(); first.symlink_to(tmp_path / 'elsewhere')
    with pytest.raises(OSError):
        probe.prepare_vst_fixture(target)


@pytest.mark.parametrize('integration,software', [(None, '1'), ('1', None), (None, None)])
def test_stream_test_requires_verified_software_integration(monkeypatch, integration, software):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    monkeypatch.setenv('RUN_NEWSRS_STREAM_CONTROL', '1')
    for name, value in [('RUN_NEWSRS_INTEGRATION', integration), ('RUN_BROWSER_SOFTWARE', software)]:
        if value is None: monkeypatch.delenv(name, raising=False)
        else: monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit, match='Stream test requires isolated software integration'):
        exec(probe.SMOKE, {'result':dict(probe.EXPECTED), 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})


@pytest.mark.parametrize('stream,managed', [('1', None), (None, '1')])
def test_combined_stream_requires_managed_audio_and_stream_isolation(monkeypatch, stream, managed):
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    for name in ('RUN_NEWSRS_INTEGRATION','RUN_BROWSER_SOFTWARE','RUN_NEWSRS_AUDIO',
                 'RUN_NEWSRS_AUDIO_PLAYLIST','RUN_NEWSRS_AUDIO_HLS_TS','RUN_NEWSRS_AUDIO_PRODUCT','RUN_NEWSRS_AV_STREAM'):
        monkeypatch.setenv(name, '1')
    for name, value in [('RUN_NEWSRS_STREAM_CONTROL',stream), ('RUN_NEWSRS_AUDIO_MANAGED',managed)]:
        if value is None: monkeypatch.delenv(name, raising=False)
        else: monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit, match='Combined stream requires isolated managed audio'):
        exec(probe.SMOKE, {'result':dict(probe.EXPECTED), 'EXPECTED':probe.EXPECTED, 'os':__import__('os')})
