#!/usr/bin/env python3
"""Inspect candidate Flatpak restrictions without starting OBS or portals.

This is a non-GUI probe, not an authorization to run an OBS instance.
"""
import json
import os
import secrets
import socket
from pathlib import Path
import subprocess
import sys
import tempfile


CHILD = r'''
import ctypes, json, os, socket, subprocess, sys
from pathlib import Path
shared, secret, host_config, flatpak_config = map(Path, sys.argv[1:5])
virtual_display = sys.argv[5] == 'virtual-display'
host_port = int(sys.argv[6])
abstract_name = sys.argv[7]
host_ids = json.loads(sys.argv[8])
config = Path(os.environ['XDG_CONFIG_HOME'])
marker = config / 'profile-marker.txt'
result = {
    'app_id': os.environ.get('FLATPAK_ID'),
    'test_config_is_requested': config == shared / 'config',
    'test_marker_readable': marker.read_text() == 'newsrs-isolation-marker',
    'outside_test_secret_visible': secret.exists(),
    'outside_secret_visible_through_symlink': (shared / 'outside-link').exists(),
    'ordinary_obs_profile_visible': host_config.exists(),
    'flatpak_obs_profile_visible': flatpak_config.exists(),
    'document_portal_visible': (Path(os.environ['XDG_RUNTIME_DIR']) / 'doc').exists() or (Path('/run/user') / str(os.getuid()) / 'doc').exists(),
    'display_present': bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')),
}
marker.write_text('newsrs-isolation-confirmed')
result['test_marker_writable'] = marker.read_text() == 'newsrs-isolation-confirmed'
addr = os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')
result['session_address_present'] = bool(addr)
result['session_address_simple'] = not addr or (addr.startswith('unix:path=') and ';' not in addr)
native_runtime = Path('/run/user') / str(os.getuid())
paths = [Path(os.environ['XDG_RUNTIME_DIR']) / 'bus',
         Path(os.environ['XDG_RUNTIME_DIR']) / 'app/com.obsproject.Studio/bus',
         native_runtime / 'bus', native_runtime / 'app/com.obsproject.Studio/bus',
         native_runtime / 'at-spi/bus']
if addr.startswith('unix:path='):
    paths.append(Path(addr[len('unix:path='):].split(',', 1)[0]))
connection = False
for path in paths:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(.5)
    try:
        s.connect(str(path))
        connection = True
    except OSError:
        pass
    finally:
        s.close()
result['session_bus_connectable'] = connection
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as abstract:
    abstract.settimeout(.5)
    try:
        abstract.connect('\0' + abstract_name)
        result['host_abstract_socket_reachable'] = True
    except OSError:
        result['host_abstract_socket_reachable'] = False

def same_as_host(path, host_key):
    try:
        info = path.stat()
        return [info.st_dev, info.st_ino] == host_ids[host_key]
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return False
    except OSError:
        return None
# Compare metadata only; never read a user's OBS profile or cache contents.
result['synthetic_metadata_matches'] = same_as_host(shared / 'config', 'synthetic')
result['var_config_matches_host_app_config'] = same_as_host(Path('/var/config'), 'config')
result['var_data_matches_host_app_data'] = same_as_host(Path('/var/data'), 'data')
result['var_cache_matches_host_app_cache'] = same_as_host(Path('/var/cache'), 'cache')
profiles = [same_as_host(Path('/var/config/obs-studio'), name) for name in ('flatpak_obs', 'native_obs')]
result['var_obs_matches_host_profile'] = True if True in profiles else False if all(x is False for x in profiles) else None
runtime = Path(os.environ['XDG_RUNTIME_DIR'])
home = Path.home()
# Existence checks only: do not connect to a user's sound server or display.
# The single display created by xvfb-run is the only acceptable X socket.
xsocket = Path('/tmp/.X11-unix')
display_name = os.environ.get('DISPLAY', '')
number = display_name.rsplit(':', 1)[-1].split('.', 1)[0]
expected_x_socket = 'X' + number if number.isdigit() else ''
try:
    x_sockets = sorted(p.name for p in xsocket.iterdir() if p.name.startswith('X'))
except FileNotFoundError:
    x_sockets = []
result['test_x_socket_present'] = bool(expected_x_socket and expected_x_socket in x_sockets)
result['other_x_socket_count'] = len([name for name in x_sockets if name != expected_x_socket])
result['pipewire_socket_visible'] = any((folder / name).exists() for folder in (runtime, native_runtime) for name in ('pipewire-0', 'pipewire-1', 'pulse/native'))
result['system_bus_socket_visible'] = Path('/run/dbus/system_bus_socket').exists()
result['other_obs_profile_in_sandbox_home_visible'] = (home / '.config/obs-studio').exists() or (home / '.var/app/com.obsproject.Studio/config/obs-studio').exists()
result['home_is_test_folder'] = home == shared / 'home'
result['runtime_is_test_folder'] = runtime == shared / 'runtime'
result['session_address_is_test_path'] = addr == 'unix:path=' + str(shared / 'no-session-bus')
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as external:
    external.settimeout(.5)
    result['host_test_listener_reachable'] = external.connect_ex(('127.0.0.1', host_port)) == 0
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
    listener.bind(('127.0.0.1', 0)); listener.listen(1); listener.settimeout(3)
    port = listener.getsockname()[1]
    code = 'import socket,sys; s=socket.create_connection(("127.0.0.1",int(sys.argv[1])),2); s.sendall(b"isolation-test"); s.close()'
    process = subprocess.Popen([sys.executable, '-I', '-S', '-c', code, str(port)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(2); message = conn.recv(64)
        result['sandbox_child_loopback_works'] = message == b'isolation-test' and process.wait(timeout=3) == 0
    except (OSError, subprocess.TimeoutExpired):
        result['sandbox_child_loopback_works'] = False
    finally:
        if process.poll() is None: process.kill(); process.wait()
result['dri_directory_present'] = Path('/dev/dri').exists()
if virtual_display:
    x11 = ctypes.CDLL('libX11.so.6')
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = x11.XOpenDisplay(None)
    result['display_connectable'] = bool(display)
    if display:
        x11.XCloseDisplay(display)
print(json.dumps(result))
'''


def main():
    if sys.argv[1:] == ['--virtual-display']:
        try:
            run = subprocess.run(['xvfb-run', '-a', '-s', '-screen 0 640x480x24 -nolisten tcp',
                                  sys.executable, __file__, '--_virtual-display-child'],
                                 text=True, capture_output=True, timeout=45)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f'Virtual-display probe failed: {type(exc).__name__}', file=sys.stderr)
            return 1
        print(run.stdout, end='')
        print(run.stderr, end='', file=sys.stderr)
        return run.returncode
    virtual_display = sys.argv[1:] == ['--_virtual-display-child']
    negative_control = sys.argv[1:] == ['--negative-network-control']
    if len(sys.argv) != 1 and not virtual_display and not negative_control:
        print('This probe cannot start OBS; accepts --virtual-display or --negative-network-control.', file=sys.stderr)
        return 2
    if virtual_display:
        authority = Path(os.environ.get('XAUTHORITY', '/nonexistent'))
        if not authority.is_file() or not authority.parent.name.startswith('xvfb-run.'):
            print('Virtual display must be started by xvfb-run.', file=sys.stderr)
            return 2
    user_root = Path.home()
    host_config = user_root / '.config/obs-studio'
    flatpak_config = user_root / '.var/app/com.obsproject.Studio/config/obs-studio'
    if not host_config.is_dir() or not flatpak_config.is_dir():
        print('Cannot compare isolation: expected profile locations do not both exist.', file=sys.stderr)
        return 2
    app_root = flatpak_config.parent.parent
    host_ids = {}
    for key, path in [('native_obs', host_config), ('flatpak_obs', flatpak_config),
                      ('config', app_root / 'config'), ('data', app_root / 'data'), ('cache', app_root / 'cache')]:
        try:
            info = path.stat()
            if not path.is_dir(): raise OSError('not a directory')
            host_ids[key] = [info.st_dev, info.st_ino]
        except OSError:
            print('Cannot compare isolation: expected app data directories are unavailable.', file=sys.stderr)
            return 2
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-isolation-') as tmp:
        root = Path(tmp)
        shared = root / 'shared'
        (shared / 'config').mkdir(parents=True)
        (shared / 'data').mkdir()
        (shared / 'cache').mkdir()
        (shared / 'home').mkdir()
        (shared / 'runtime').mkdir(mode=0o700)
        (shared / 'state').mkdir()
        info = (shared / 'config').stat()
        host_ids['synthetic'] = [info.st_dev, info.st_ino]
        marker = shared / 'config/profile-marker.txt'
        marker.write_text('newsrs-isolation-marker')
        secret = root / 'not-shared.txt'
        secret.write_text('synthetic-test-only')
        (shared / 'outside-link').symlink_to(secret)
        command = ['flatpak', 'run', '--sandbox', '--no-session-bus',
                   '--share=network' if negative_control else '--unshare=network',
                   '--nosocket=wayland', '--nosocket=pulseaudio', '--nodevice=all',
                   *(['--socket=x11', '--device=dri'] if virtual_display else ['--nosocket=x11']),
                   f'--filesystem={shared}', f'--env=XDG_CONFIG_HOME={shared}/config',
                   f'--env=XDG_DATA_HOME={shared}/data', f'--env=XDG_CACHE_HOME={shared}/cache',
                   f'--env=HOME={shared}/home', f'--env=XDG_RUNTIME_DIR={shared}/runtime',
                   f'--env=XDG_STATE_HOME={shared}/state', f'--env=DBUS_SESSION_BUS_ADDRESS=unix:path={shared}/no-session-bus',
                   '--unset-env=PIPEWIRE_REMOTE', '--unset-env=PIPEWIRE_RUNTIME_DIR',
                   '--unset-env=PULSE_SERVER', '--unset-env=DBUS_STARTER_ADDRESS',
                   '--unset-env=DBUS_STARTER_BUS_TYPE', '--unset-env=AT_SPI_BUS_ADDRESS', '--unset-env=WAYLAND_DISPLAY',
                   '--command=python3', 'com.obsproject.Studio', '-I', '-S', '-c', CHILD,
                   str(shared), str(secret), str(host_config), str(flatpak_config),
                   'virtual-display' if virtual_display else 'headless']
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as host_listener, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as abstract_listener:
                host_listener.bind(('127.0.0.1', 0)); host_listener.listen(1); host_listener.settimeout(2)
                abstract_name = 'newsrs-isolation-' + secrets.token_hex(16)
                abstract_listener.bind('\0' + abstract_name); abstract_listener.listen(1); abstract_listener.settimeout(2)
                # Positive controls exercise only our own synthetic listeners.
                with socket.create_connection(host_listener.getsockname(), timeout=2):
                    accepted, _ = host_listener.accept(); accepted.close()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as check:
                    check.settimeout(2); check.connect('\0' + abstract_name)
                    accepted, _ = abstract_listener.accept(); accepted.close()
                command.extend([str(host_listener.getsockname()[1]), abstract_name, json.dumps(host_ids, separators=(',', ':'))])
                completed = subprocess.run(command, text=True, capture_output=True, timeout=30, check=True)
            result = json.loads(completed.stdout)
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            print(f'Isolation probe failed: {type(exc).__name__}', file=sys.stderr)
            return 1
        expected = {'app_id': 'com.obsproject.Studio', 'test_config_is_requested': True,
                    'test_marker_readable': True, 'test_marker_writable': True,
                    'outside_test_secret_visible': False, 'outside_secret_visible_through_symlink': False,
                    'session_address_simple': True, 'ordinary_obs_profile_visible': False,
                    'flatpak_obs_profile_visible': False, 'document_portal_visible': False,
                    'display_present': virtual_display, 'session_bus_connectable': False,
                    'other_x_socket_count': 0, 'pipewire_socket_visible': False, 'system_bus_socket_visible': False,
                    'other_obs_profile_in_sandbox_home_visible': False,
                    'home_is_test_folder': True, 'runtime_is_test_folder': True,
                    'session_address_is_test_path': True, 'host_test_listener_reachable': False,
                    'host_abstract_socket_reachable': False, 'var_config_matches_host_app_config': False,
                    'synthetic_metadata_matches': True,
                    'var_data_matches_host_app_data': False, 'var_cache_matches_host_app_cache': False,
                    'var_obs_matches_host_profile': False,
                    'sandbox_child_loopback_works': True}
        if virtual_display:
            expected['display_connectable'] = True
            expected['test_x_socket_present'] = True
        result['host_marker_was_changed'] = marker.read_text() == 'newsrs-isolation-confirmed'
        result['pass'] = all(result.get(k) == v for k, v in expected.items()) and result['host_marker_was_changed']
        if negative_control:
            result['negative_control_pass'] = (result['host_test_listener_reachable'] and result['host_abstract_socket_reachable']
                                               and not result['pass'])
        print(json.dumps(result, ensure_ascii=False))
        return 0 if (result['negative_control_pass'] if negative_control else result['pass']) else 1


if __name__ == '__main__':
    sys.exit(main())
