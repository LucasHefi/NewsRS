#!/usr/bin/env python3
"""Exercise a pinned VST2 effect in disposable portable OBS on a hosted runner.

This starts OBS and executes native third-party code. It is restricted to an
ephemeral GitHub-hosted Windows runner, a fresh RUNNER_TEMP directory, and
the two expected binaries. It must not target a user's OBS instance.
"""
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import sys
import time
import wave

from obs_websocket_probe import read_exact, receive, send

OBS_SHA = '0d9436451c2d772b33428e3fdae9776f071895c335de17283176306fb72651d3'
PLUGIN_SHA = '1d97d46f6faef872a4003ed7118a8451c6f1be1d83560726a73fd56a124cb504'


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def module_loaded(pid, expected):
    """Inspect only the test OBS process, without opening or loading the DLL."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    psapi = ctypes.WinDLL('psapi', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    psapi.EnumProcessModulesEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
    psapi.GetModuleFileNameExW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    process = kernel.OpenProcess(0x0400 | 0x0010, False, pid)
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        modules = (wintypes.HMODULE * 4096)()
        needed = wintypes.DWORD()
        if not psapi.EnumProcessModulesEx(process, modules, ctypes.sizeof(modules), ctypes.byref(needed), 3):
            raise ctypes.WinError(ctypes.get_last_error())
        if needed.value > ctypes.sizeof(modules):
            raise RuntimeError('Too many OBS modules')
        for module in modules[:needed.value // ctypes.sizeof(wintypes.HMODULE)]:
            name = ctypes.create_unicode_buffer(32768)
            if psapi.GetModuleFileNameExW(process, module, name, len(name)) and Path(name.value).resolve() == expected:
                return True
        return False
    finally:
        kernel.CloseHandle(process)


def listener_owned_by(port, pid):
    """Require the test OBS process to own the loopback listener before writes."""
    class Row(ctypes.Structure):
        _fields_ = [(name, wintypes.DWORD) for name in
                    ('state', 'local_address', 'local_port', 'remote_address', 'remote_port', 'owner')]
    table = ctypes.WinDLL('iphlpapi', use_last_error=True).GetExtendedTcpTable
    table.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                      wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
    size = wintypes.DWORD(0)
    if table(None, ctypes.byref(size), False, 2, 3, 0) != 122 or size.value > 16 * 1024 * 1024:
        raise RuntimeError('Cannot inspect test listener')
    buffer = ctypes.create_string_buffer(size.value)
    if table(buffer, ctypes.byref(size), False, 2, 3, 0) != 0:
        raise RuntimeError('Cannot inspect test listener')
    count = wintypes.DWORD.from_buffer(buffer).value
    if count > (size.value - ctypes.sizeof(wintypes.DWORD)) // ctypes.sizeof(Row):
        raise RuntimeError('Invalid listener table')
    rows = (Row * count).from_buffer(buffer, ctypes.sizeof(wintypes.DWORD))
    return any(socket.ntohs(row.local_port & 0xffff) == port and row.owner == pid for row in rows)


def connect(port, password):
    sock = socket.create_connection(('127.0.0.1', port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode('ascii')
    sock.sendall((f'GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n'
                  f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
    header = b''
    while not header.endswith(b'\r\n\r\n') and len(header) < 16384:
        header += read_exact(sock, 1)
    expected = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
    headers = {name.strip().lower(): value.strip() for line in header.split(b'\r\n')[1:] if b':' in line
               for name, value in [line.split(b':', 1)]}
    if not header.startswith(b'HTTP/1.1 101') or headers.get(b'sec-websocket-accept') != expected:
        raise RuntimeError('OBS WebSocket handshake failed')
    hello = receive(sock)
    if hello.get('op') != 0 or 'authentication' not in hello['d']:
        raise RuntimeError('OBS authentication was not enabled')
    auth = hello['d']['authentication']
    secret = base64.b64encode(hashlib.sha256((password + auth['salt']).encode()).digest()).decode()
    token = base64.b64encode(hashlib.sha256((secret + auth['challenge']).encode()).digest()).decode()
    send(sock, {'op': 1, 'd': {'rpcVersion': 1, 'authentication': token, 'eventSubscriptions': 0}})
    if receive(sock).get('op') != 2:
        raise RuntimeError('OBS authentication failed')
    return sock


def call(sock, request, data=None):
    payload = {'requestType': request, 'requestId': request}
    if data is not None:
        payload['requestData'] = data
    send(sock, {'op': 6, 'd': payload})
    reply = receive(sock)
    if reply.get('op') != 7 or reply['d']['requestId'] != request or not reply['d']['requestStatus']['result']:
        raise RuntimeError(f'OBS {request} failed: {reply}')
    return reply['d'].get('responseData', {})


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 2):
        raise SystemExit('Only an explicit disposable GitHub-hosted Windows runner is supported.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    root = Path(sys.argv[1]).resolve(strict=True)
    if root != runner / 'newsrs-obs-vst2' or not root.is_dir():
        raise RuntimeError('Unexpected temporary test directory')
    obs = root / 'obs/bin/64bit/obs64.exe'
    plugin = root / '3BandEQ-vst.dll'
    if not obs.is_file() or not plugin.is_file() or digest(plugin) != PLUGIN_SHA:
        raise RuntimeError('Expected OBS or verified VST2 effect is missing')
    # The workflow verifies the official OBS archive before extraction. This
    # sentinel prevents the test from running outside that prepared directory.
    if (root / 'verified-obs-archive.sha256').read_text().strip() != OBS_SHA:
        raise RuntimeError('OBS archive verification is missing')
    portable = root / 'obs'
    (portable / 'portable_mode.txt').write_text('')
    config = portable / 'config/obs-studio'
    if config.exists():
        raise RuntimeError('OBS profile was not fresh')
    (config / 'plugin_config/obs-websocket').mkdir(parents=True)
    (config / 'user.ini').write_text('[General]\nFirstRun=true\n')
    for name in ('appdata', 'localappdata'):
        (root / name).mkdir()
    sound = root / 'synthetic.wav'
    with wave.open(str(sound), 'wb') as target:
        target.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        target.writeframes(b''.join(struct.pack('<hh', *(int(9000 * math.sin(2 * math.pi * hz * i / 48000))
                                                          for hz in (440, 660))) for i in range(48000 * 5)))
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    password = secrets.token_urlsafe(32)
    (config / 'plugin_config/obs-websocket/config.json').write_text(json.dumps({
        'first_load': False, 'server_enabled': True, 'server_port': port,
        'auth_required': True, 'server_password': password, 'alerts_enabled': False}))
    env = {key: value for key, value in os.environ.items() if not key.startswith(('GITHUB_', 'ACTIONS_', 'INPUT_'))}
    env.update({'APPDATA': str(root / 'appdata'), 'LOCALAPPDATA': str(root / 'localappdata')})
    log_path = root / 'obs-console.log'
    with log_path.open('wb') as log:
        process = subprocess.Popen([str(obs), '--portable', '--multi', '--disable-updater', '--only-bundled-plugins',
                                    '--disable-missing-files-check'], cwd=obs.parent, env=env,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f'OBS exited before becoming ready: {process.returncode}')
                try:
                    if not listener_owned_by(port, process.pid):
                        time.sleep(.5)
                        continue
                    sock = connect(port, password)
                    break
                except (OSError, RuntimeError):
                    time.sleep(.5)
            else:
                raise RuntimeError('OBS did not become ready')
            with sock:
                version = call(sock, 'GetVersion')
                if version.get('obsVersion') != '33.0.1':
                    raise RuntimeError('Unexpected OBS version')
                if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
                    raise RuntimeError('Unexpected active output')
                if 'vst_filter' not in call(sock, 'GetSourceFilterKindList')['sourceFilterKinds']:
                    raise RuntimeError('OBS does not provide a VST2 filter')
                scene = call(sock, 'GetSceneList')['currentProgramSceneName']
                call(sock, 'CreateInput', {'sceneName': scene, 'inputName': 'NewsRS synthetic Windows tone',
                     'inputKind': 'ffmpeg_source', 'inputSettings': {'is_local_file': True, 'local_file': str(sound),
                     'looping': True}, 'sceneItemEnabled': True})
                call(sock, 'CreateSourceFilter', {'sourceName': 'NewsRS synthetic Windows tone',
                     'filterName': 'NewsRS VST2', 'filterKind': 'vst_filter',
                     'filterSettings': {'plugin_path': str(plugin)}})
                data = call(sock, 'GetSourceFilter', {'sourceName': 'NewsRS synthetic Windows tone', 'filterName': 'NewsRS VST2'})
                if data.get('filterKind') != 'vst_filter' or data.get('filterSettings', {}).get('plugin_path') != str(plugin):
                    raise RuntimeError('OBS filter settings do not match')
                if not module_loaded(process.pid, plugin.resolve()):
                    raise RuntimeError('OBS did not load the expected VST2 DLL')
                states = []
                for enabled in (False, True):
                    call(sock, 'SetSourceFilterEnabled', {'sourceName': 'NewsRS synthetic Windows tone',
                         'filterName': 'NewsRS VST2', 'filterEnabled': enabled})
                    data = call(sock, 'GetSourceFilter', {'sourceName': 'NewsRS synthetic Windows tone', 'filterName': 'NewsRS VST2'})
                    if data.get('filterEnabled') is not enabled:
                        raise RuntimeError('OBS did not retain the requested filter state')
                    states.append(enabled)
                media = None
                for _ in range(30):
                    media = call(sock, 'GetMediaInputStatus', {'inputName': 'NewsRS synthetic Windows tone'}).get('mediaState')
                    if media == 'OBS_MEDIA_STATE_PLAYING':
                        break
                    time.sleep(.2)
                if media != 'OBS_MEDIA_STATE_PLAYING':
                    raise RuntimeError('Synthetic media source did not play')
                call(sock, 'RemoveInput', {'inputName': 'NewsRS synthetic Windows tone'})
                if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
                    raise RuntimeError('Unexpected active output after test')
                print(json.dumps({'ok': True, 'obs_version': version['obsVersion'],
                    'websocket_version': version['obsWebSocketVersion'], 'vst2_module_loaded': True,
                    'plugin_sha256': PLUGIN_SHA, 'filter_states': states, 'synthetic_media_playing': True,
                    'stream_active': False, 'recording_active': False, 'temporary_source_removed': True}))
        except BaseException:
            log.flush()
            paths = sorted((config / 'logs').glob('*.txt')) if (config / 'logs').exists() else []
            for path in paths[-1:]:
                text = path.read_text(errors='replace').replace(password, '[redacted]')
                print('OBS diagnostic tail:\n' + '\n'.join(text.splitlines()[-45:]), file=sys.stderr)
            raise
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == '__main__':
    main()
