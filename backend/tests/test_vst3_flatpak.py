import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from newsrs import vst3_api, vst3_flatpak, vst3_process
from newsrs.vst3_snapshot import stage_vst3

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Flatpak and Linux filesystem controls')


@pytest.fixture
def flatpak_stage(tmp_path, monkeypatch):
    data = tmp_path / 'data'; data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    monkeypatch.setattr(vst3_flatpak, 'in_flatpak', lambda: True)
    monkeypatch.setattr(vst3_flatpak, 'available', lambda: True)
    host = tmp_path / 'host'; host.write_bytes(b'host'); host.chmod(0o700)
    plugin = tmp_path / 'effect.vst3'; plugin.mkdir(); (plugin / 'effect.so').write_bytes(b'plugin')
    with stage_vst3(host, plugin) as result:
        yield data, result


def test_flatpak_snapshot_is_private_host_visible_and_cleaned(flatpak_stage):
    data, result = flatpak_stage
    parent = result['host'].parent
    assert parent.parent == data and result['plugin'].parent == parent
    assert (parent / vst3_flatpak.MARKER).is_file()
    assert (parent / vst3_flatpak.MARKER).stat().st_mode & 0o077 == 0
    assert result['host'].read_bytes() == b'host'
    command = vst3_process._command(result['host'], result['plugin'], '--list', test_port=12345)
    assert command[:4] == [sys.executable, '-I', '-S', '-c']
    assert command[4] == vst3_flatpak.PARENT_GUARD and command[5] == str(os.getpid())
    assert '--sandbox' in command and '--no-network' in command and '--watch-bus' in command
    assert '--sandbox-expose-path-ro=' + str(result['host']) in command
    assert '--sandbox-expose-path-ro=' + str(result['plugin']) in command
    assert '--host' not in command


def test_flatpak_negative_controls_must_reject_both_leak_and_network(flatpak_stage, monkeypatch):
    _, staged = flatpak_stage
    commands = []
    def run(cmd, **_kwargs):
        commands.append(cmd)
        network = '--sandbox' not in cmd
        return SimpleNamespace(returncode=97, stdout=b'NRSV3_GUARD_NETWORK' if network else b'NRSV3_GUARD_REJECTED')
    monkeypatch.setattr(vst3_process.subprocess, 'run', run)
    assert vst3_process.isolation_negative_control(staged['host'], staged['plugin'], '--list')
    assert len(commands) == 2
    assert '--sandbox-expose-path-ro=' + str(staged['host'].parent / vst3_flatpak.MARKER) in commands[0]
    monkeypatch.setattr(vst3_process.subprocess, 'run', lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout=b''))
    assert not vst3_process.isolation_negative_control(staged['host'], staged['plugin'], '--list')


def test_flatpak_snapshot_refuses_nonprivate_or_symlinked_data(tmp_path, monkeypatch):
    data = tmp_path / 'data'; data.mkdir(mode=0o755); data.chmod(0o755)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    monkeypatch.setattr(vst3_flatpak, 'in_flatpak', lambda: True)
    host = tmp_path / 'host'; host.write_bytes(b'host'); host.chmod(0o700)
    plugin = tmp_path / 'effect.vst3'; plugin.mkdir()
    with pytest.raises(vst3_process.Vst3Error, match='bezpečně připravit'):
        with stage_vst3(host, plugin): pass
    data.chmod(0o700)
    link = tmp_path / 'link'; link.symlink_to(data, target_is_directory=True)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(link))
    with pytest.raises(vst3_process.Vst3Error, match='bezpečně připravit'):
        with stage_vst3(host, plugin): pass


def test_flatpak_missing_marker_fails_closed(flatpak_stage):
    _, staged = flatpak_stage
    (staged['host'].parent / vst3_flatpak.MARKER).unlink()
    with pytest.raises(vst3_process.Vst3Error, match='Flatpaku není dostupný'):
        vst3_process._command(staged['host'], staged['plugin'], '--list', test_port=12345)


def test_flatpak_status_requires_portal(monkeypatch):
    monkeypatch.setattr(vst3_flatpak, 'in_flatpak', lambda: True)
    monkeypatch.setattr(vst3_flatpak, 'available', lambda: False)
    assert not vst3_api._available()
    monkeypatch.setattr(vst3_flatpak, 'available', lambda: True)
    assert vst3_api._available() is (os.name == 'posix' and sys.platform == 'linux')


def test_flatpak_availability_requires_visible_session_socket(tmp_path, monkeypatch):
    import socket
    monkeypatch.setattr(vst3_flatpak, 'in_flatpak', lambda: True)
    real_is_file = Path.is_file
    monkeypatch.setattr(Path, 'is_file', lambda path: True if str(path) == '/usr/bin/flatpak-spawn' else real_is_file(path))
    path = tmp_path / 'bus socket'
    monkeypatch.setenv('DBUS_SESSION_BUS_ADDRESS', 'unix:path=' + str(path).replace(' ', '%20') + ',guid=test')
    assert not vst3_flatpak.available()
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path)); server.listen()
        assert vst3_flatpak.available()
    path.unlink()
    assert not vst3_flatpak.available()
