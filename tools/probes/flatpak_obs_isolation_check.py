#!/usr/bin/env python3
"""Inspect candidate Flatpak restrictions without starting OBS or portals.

This is a non-GUI probe, not an authorization to run an OBS instance.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


CHILD = r'''
import ctypes, json, os, socket, sys
from pathlib import Path
shared, secret, host_config, flatpak_config = map(Path, sys.argv[1:5])
virtual_display = sys.argv[5] == 'virtual-display'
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
    'document_portal_visible': (Path(os.environ['XDG_RUNTIME_DIR']) / 'doc').exists(),
    'display_present': bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')),
}
marker.write_text('newsrs-isolation-confirmed')
result['test_marker_writable'] = marker.read_text() == 'newsrs-isolation-confirmed'
addr = os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')
result['session_address_present'] = bool(addr)
result['session_address_simple'] = not addr or (addr.startswith('unix:path=') and ';' not in addr)
paths = [Path(os.environ['XDG_RUNTIME_DIR']) / 'bus',
         Path(os.environ['XDG_RUNTIME_DIR']) / 'app/com.obsproject.Studio/bus']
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
    if len(sys.argv) != 1 and not virtual_display:
        print('This probe cannot start OBS and accepts only --virtual-display.', file=sys.stderr)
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
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-isolation-') as tmp:
        root = Path(tmp)
        shared = root / 'shared'
        (shared / 'config').mkdir(parents=True)
        (shared / 'data').mkdir()
        (shared / 'cache').mkdir()
        marker = shared / 'config/profile-marker.txt'
        marker.write_text('newsrs-isolation-marker')
        secret = root / 'not-shared.txt'
        secret.write_text('synthetic-test-only')
        (shared / 'outside-link').symlink_to(secret)
        command = ['flatpak', 'run', '--sandbox', '--no-session-bus', '--unshare=network',
                   '--nosocket=wayland', '--nosocket=pulseaudio', '--nodevice=all',
                   *(['--socket=x11', '--device=dri'] if virtual_display else ['--nosocket=x11']),
                   f'--filesystem={shared}', f'--env=XDG_CONFIG_HOME={shared}/config',
                   f'--env=XDG_DATA_HOME={shared}/data', f'--env=XDG_CACHE_HOME={shared}/cache',
                   '--command=python3', 'com.obsproject.Studio', '-I', '-S', '-c', CHILD,
                   str(shared), str(secret), str(host_config), str(flatpak_config),
                   'virtual-display' if virtual_display else 'headless']
        try:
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
                    'display_present': virtual_display, 'session_bus_connectable': False}
        if virtual_display:
            expected['display_connectable'] = True
        result['host_marker_was_changed'] = marker.read_text() == 'newsrs-isolation-confirmed'
        result['pass'] = all(result.get(k) == v for k, v in expected.items()) and result['host_marker_was_changed']
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
