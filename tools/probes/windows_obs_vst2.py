#!/usr/bin/env python3
"""Exercise a pinned VST2 effect in disposable portable OBS on a hosted runner.

This starts OBS and executes native third-party code. It is restricted to an
ephemeral GitHub-hosted Windows runner, a fresh RUNNER_TEMP directory, and
the two expected binaries. It must not target a user's OBS instance.
"""
import base64
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
from uuid import uuid4
import wave
import zlib

from obs_websocket_probe import read_exact, receive, send
from ts_timing_observer import LoopbackRelay

OBS_SHA = '0d9436451c2d772b33428e3fdae9776f071895c335de17283176306fb72651d3'
PLUGIN_SHA = '1d97d46f6faef872a4003ed7118a8451c6f1be1d83560726a73fd56a124cb504'
BITCRUSH_SHA = '5a813fe35cbff61cd90de7bd4cb69324efde453edbaf028eafe59fa3e2919c71'
FFMPEG_SHA = '2ce797a0f88d7f067180338fb227f7b1928ea727bd9a4d7a1d022f7c52af71a3'


def verify_windows_encoder_pipe(ffmpeg):
    """Exercise the portable reader with a real, synthetic FFmpeg subprocess."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend' / 'newsrs'))
    from sandbox_live_audio import WindowsPipeReader
    process = subprocess.Popen([str(ffmpeg), '-nostdin', '-v', 'error', '-protocol_whitelist', 'pipe',
        '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', 'pipe:0', '-vn', '-sn', '-dn',
        '-c:a', 'aac', '-b:a', '160k', '-muxdelay', '0', '-flush_packets', '1', '-f', 'mpegts', 'pipe:1'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
    reader = WindowsPipeReader(process.stdout)
    def feed():
        try:
            data = memoryview(bytes(48000 * 4))
            while data:
                written = process.stdin.write(data)
                if not written: raise OSError('Encoder input closed')
                data = data[written:]
        finally:
            process.stdin.close()
    feeder = threading.Thread(target=feed, daemon=True); feeder.start()
    transport = bytearray(); deadline = time.monotonic() + 20
    try:
        while time.monotonic() < deadline:
            chunk = reader.read(.5)
            if chunk is None: continue
            if not chunk: break
            transport.extend(chunk)
            if len(transport) > 1024 * 1024: raise RuntimeError('Unexpected synthetic transport size')
        else: raise RuntimeError('Windows encoder pipe did not finish')
        if process.wait(timeout=5) or not transport or len(transport) % 188 or any(transport[i] != 0x47 for i in range(0, len(transport), 188)):
            raise RuntimeError('Invalid synthetic MPEG-TS output')
        return {'synthetic_mpegts_bytes': len(transport), 'encoder_exit_code': process.returncode}
    finally:
        if process.poll() is None: process.kill(); process.wait(timeout=5)
        feeder.join(timeout=2); process.stdout.close(); reader.close()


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


class ObsRequestError(RuntimeError):
    def __init__(self, request, code):
        super().__init__(f'OBS {request} failed with code {code}')
        self.code = code


def call(sock, request, data=None):
    payload = {'requestType': request, 'requestId': request}
    if data is not None:
        payload['requestData'] = data
    send(sock, {'op': 6, 'd': payload})
    reply = receive(sock)
    if reply.get('op') != 7 or reply['d']['requestId'] != request:
        raise RuntimeError(f'Unexpected OBS {request} response')
    if not reply['d']['requestStatus']['result']:
        raise ObsRequestError(request, reply['d']['requestStatus'].get('code'))
    return reply['d'].get('responseData', {})


def wait_until_ready(sock):
    for _ in range(100):
        try:
            return call(sock, 'GetVersion')
        except ObsRequestError as error:
            if error.code != 207:
                raise
            time.sleep(.1)
    raise RuntimeError('OBS did not finish loading its initial profile')


def inspect_product(client, port, password, source='NewsRS synthetic Windows tone'):
    result = client.post('/api/v1/obs/vst/inspect', json={'port': port, 'password': password,
                         'source_name': source})
    if result.status_code != 200:
        raise RuntimeError(f'NewsRS OBS inspect failed: {result.status_code}')
    value = result.json()
    filters = [entry for entry in value['filters'] if entry['name'] == 'NewsRS test bitcrusher']
    if len(filters) != 1 or filters[0]['plugin'] != 'MaBitcrush-vst.dll':
        raise RuntimeError('NewsRS did not identify the expected VST2 filter')
    if password in result.text or 'MaBitcrush-vst.dll' not in result.text or 'newsrs-obs-vst2' in result.text:
        raise RuntimeError('Unexpected data in NewsRS VST response')
    return value, filters[0]


def toggle_product(client, port, password, enabled, source='NewsRS synthetic Windows tone'):
    state, filt = inspect_product(client, port, password, source)
    if state['stream_active'] is not False or state['recording_active'] is not True:
        raise RuntimeError('NewsRS did not observe the expected output states')
    if filt['enabled'] is enabled:
        raise RuntimeError('Unexpected starting VST2 filter state')
    payload = {'port': port, 'password': password, 'source_name': source,
               'source_uuid': state['source_uuid'], 'filter_name': filt['name'],
               'expected_settings_sha256': filt['settings_sha256'], 'expected_index': filt['index'],
               'expected_enabled': filt['enabled'], 'expected_stream_active': state['stream_active'],
               'expected_recording_active': state['recording_active'], 'enabled': enabled, 'confirmed': True}
    result = client.post('/api/v1/obs/vst/toggle', json=payload)
    if result.status_code != 200 or result.json().get('outcome') != 'changed' or result.json()['filter']['enabled'] is not enabled:
        raise RuntimeError(f'NewsRS VST2 toggle failed: {result.status_code} {result.json().get("outcome")}')
    if password in result.text or 'newsrs-obs-vst2' in result.text:
        raise RuntimeError('Unexpected sensitive data in NewsRS VST response')


@contextmanager
def installed_product(runner, root):
    """Connect only to this run's installed application, never an existing server."""
    from windows_ui_smoke import app_ready, stop, wait_for
    import httpx
    launcher = runner / 'newsrs-installed' / 'NewsRS.cmd'
    if not launcher.is_file():
        raise RuntimeError('Expected the installer-created test launcher')
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 18765))
    process = None
    with (root / 'newsrs-server.log').open('wb') as log:
        try:
            process = subprocess.Popen([os.environ['COMSPEC'], '/d', '/c', str(launcher)],
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            wait_for(lambda: app_ready(process), timeout=60)
            with httpx.Client(base_url='http://127.0.0.1:18765', trust_env=False, timeout=30) as client:
                yield client
        finally:
            if process:
                stop(process, tree=True)


def browser_toggle_effect(root, sock, port, password):
    """Exercise the installed UI against the same verified disposable OBS."""
    from windows_ui_smoke import BASE, Browser, wait_for
    browser = Browser(root)
    def element(xpath):
        return wait_for(lambda: browser.run('POST', '/element', {'using': 'xpath', 'value': xpath})
                        .get('element-6066-11e4-a52e-4f735466cecf'))
    def click(xpath):
        browser.run('POST', '/element/' + element(xpath) + '/click', {})
    try:
        browser.run('POST', '/url', {'url': BASE + '/'})
        click("//aside//button[normalize-space()='Stream']")
        browser.run('POST', '/execute/sync', {'script': '''
const input = document.querySelector('#vst-port');
Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, String(arguments[0]));
input.dispatchEvent(new Event('input', {bubbles: true}));
''', 'args': [port]})
        browser.fill('#vst-password', password)
        browser.fill('#vst-source', 'NewsRS synthetic Windows tone')
        panel = "//section[.//h2[normalize-space()='VST2 efekty v OBS']]"
        click(panel + "//button[normalize-space()='Načíst efekty zdroje']")
        click(panel + "//li[contains(., 'NewsRS test bitcrusher')]//button[normalize-space()='Připravit zapnutí']")
        click(panel + "//label[contains(., 'Potvrzuji přepnutí filtru na tomto zdroji.')]//input")
        click(panel + "//button[normalize-space()='Přepnout efekt']")
        element(panel + "//*[contains(text(), 'OBS potvrdilo přepnutí a nově načtený stav filtru odpovídá.')]")
        state = call(sock, 'GetSourceFilter', {'sourceName': 'NewsRS synthetic Windows tone',
                     'filterName': 'NewsRS test bitcrusher'})
        if state.get('filterEnabled') is not True:
            raise RuntimeError('Browser toggle did not change the OBS filter')
        value = browser.run('GET', '/element/' + browser.element('#vst-password') + '/property/value')
        if value:
            raise RuntimeError('Password was not cleared after browser toggle')
    except Exception:
        try:
            details = browser.run('POST', '/execute/sync', {'script': '''
const section = [...document.querySelectorAll('section')].find(x => x.querySelector('h2')?.textContent === 'VST2 efekty v OBS');
return section?.innerText || 'VST2 panel unavailable';
''', 'args': []})
            print('VST2 browser state: ' + str(details).replace(password, '[redacted]'), file=sys.stderr)
        except Exception:
            pass
        raise
    finally:
        browser.close()


def browser_windows_bridge(root, ffmpeg, client):
    """Use the installed UI to start and stop its Windows audio bridge."""
    from windows_ui_smoke import BASE, Browser, wait_for
    browser = Browser(root)
    connection = None
    reader = None
    def script(code, *args):
        return browser.run('POST', '/execute/sync', {'script':code, 'args':list(args)})
    def button(label):
        return script("return Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === arguments[0] && !b.disabled)", label)
    def click_label(label):
        browser.run('POST', '/element/' + wait_for(lambda: browser.run('POST', '/element',
            {'using':'xpath', 'value':"//button[normalize-space()=" + json.dumps(label, ensure_ascii=False) + "]"})
            .get('element-6066-11e4-a52e-4f735466cecf')) + '/click', {})
    try:
        browser.run('POST', '/url', {'url':BASE + '/'})
        wait_for(lambda: button('Stream'))
        click_label('Stream')
        browser.fill('#visual-scene-name', 'Syntetická scéna mostu')
        click_label('Uložit scénu')
        wait_for(lambda: script("return document.body.innerText.includes('Vytvořit obrazovou scénu v OBS')"))
        if not script("const e=Array.from(document.querySelectorAll('label')).find(x=>x.textContent.includes('Připravit také vypnutý zvukový zdroj playlistu')); if (!e) return false; e.querySelector('input').click(); return true"):
            raise RuntimeError('Audio selection was unavailable')
        wait_for(lambda: script("return !!document.querySelector('#obs-audio-kind')"))
        script("const e=document.querySelector('#obs-audio-kind'); e.value='live'; e.dispatchEvent(new Event('change',{bubbles:true}));")
        wait_for(lambda: script("return document.body.innerText.includes('Windows propojení s OBS je experimentální')"))
        if script("return !!document.querySelector('#hls-ffmpeg-source option[value=flatpak_runtime]')"):
            raise RuntimeError('Linux-only FFmpeg choice was offered on Windows')
        browser.fill('#hls-ffmpeg-path', str(ffmpeg))
        wait_for(lambda: button('Spustit místní most'), timeout=40)
        click_label('Spustit místní most')
        wait_for(lambda: client.get('/api/v1/obs/hls-bridge').json().get('status') == 'running', timeout=50)
        wait_for(lambda: button('Ukončit místní most'), timeout=30)
        port = client.get('/api/v1/obs/hls-bridge').json()['port']
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=12)
        connection.request('GET', '/live/audio.ts')
        stream = connection.getresponse()
        if stream.status != 200:
            state = client.get('/api/v1/obs/hls-bridge/live-status')
            raise RuntimeError('Browser test listener did not connect: ' + json.dumps({
                'http_status':stream.status, 'live_status_code':state.status_code,
                'live_status':state.json() if state.status_code == 200 else None}))
        def drain():
            try:
                while stream.read1(16384): pass
            except (OSError, http.client.HTTPException):
                pass
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        wait_for(lambda: button('Přeskočit aktuální skladbu v průběžném toku'), timeout=25)
        click_label('Přeskočit aktuální skladbu v průběžném toku')
        wait_for(lambda: script("return document.body.innerText.includes('Požadavek na přeskočení byl přijat.')"), timeout=15)
        click_label('Ukončit místní most')
        wait_for(lambda: client.get('/api/v1/obs/hls-bridge').json().get('status') == 'stopped', timeout=40)
        connection.close(); connection = None
        reader.join(timeout=5); reader = None
        # A live lease must be released during shutdown, before the next start.
        wait_for(lambda: button('Spustit místní most'), timeout=30)
        click_label('Spustit místní most')
        wait_for(lambda: client.get('/api/v1/obs/hls-bridge').json().get('status') == 'running', timeout=50)
        port = client.get('/api/v1/obs/hls-bridge').json()['port']
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=12)
        connection.request('GET', '/live/audio.ts')
        restarted = connection.getresponse()
        if restarted.status != 200:
            state = client.get('/api/v1/obs/hls-bridge/live-status')
            raise RuntimeError('Listener could not reconnect after stop: ' + json.dumps({
                'http_status':restarted.status, 'live_status_code':state.status_code,
                'live_status':state.json() if state.status_code == 200 else None}))
        wait_for(lambda: button('Ukončit místní most'), timeout=30)
        click_label('Ukončit místní most')
        wait_for(lambda: client.get('/api/v1/obs/hls-bridge').json().get('status') == 'stopped', timeout=40)
        return {'ui_started_and_stopped':True, 'ui_skip_accepted':True, 'reconnected_after_stop':True,
                'windows_notice_visible':True, 'linux_option_hidden':True}
    finally:
        client.post('/api/v1/obs/hls-bridge/stop')
        if connection is not None: connection.close()
        if reader is not None: reader.join(timeout=5)
        browser.close()


def screenshot_pixels(sock, input_name, ffmpeg):
    shot = call(sock, 'GetSourceScreenshot', {'sourceName': input_name, 'imageFormat': 'png',
                                               'imageWidth': 64, 'imageHeight': 36})
    encoded = shot['imageData'].partition(',')[2]
    result = subprocess.run([str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-f', 'image2pipe', '-i', 'pipe:0',
                             '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1'],
                            input=base64.b64decode(encoded, validate=True), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=10, check=True)
    if len(result.stdout) != 64 * 36 * 3: raise RuntimeError('Unexpected visual screenshot size')
    return result.stdout


def verify_visual_scene(sock, client, port, password, ffmpeg):
    """Render one synthetic image in the disposable OBS, without output."""
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    width, height = 64, 36
    rows = (b'\0' + bytes((240, 32, 32)) * width) * height
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!IIBBBBB', width, height, 8, 2, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))
    response = client.post('/api/v1/visual/assets', content=png,
                           headers={'content-type': 'application/octet-stream', 'x-newsrs-title': 'Synthetic OBS image'})
    response.raise_for_status(); asset_id = response.json()['id']
    response = client.post('/api/v1/visual/scenes', json={'name': 'Synthetic OBS scene', 'items': [{'asset_id': asset_id}]})
    response.raise_for_status(); scene_id = response.json()['id']
    if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
        raise RuntimeError('OBS output active before visual test')
    previous = call(sock, 'GetSceneList')['currentProgramSceneName']
    response = client.post('/api/v1/obs/create-visual-scene', json={'port': port, 'password': password,
        'visual_scene_id': scene_id, 'operation_id': str(uuid4()), 'page_port': 18765})
    response.raise_for_status(); created = response.json()
    if created.get('outcome') != 'created': raise RuntimeError('NewsRS could not create the OBS visual scene')
    try:
        call(sock, 'SetCurrentProgramScene', {'sceneName': created['scene_name']})
        count = 0
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                pixels = screenshot_pixels(sock, created['input_name'], ffmpeg)
            except ObsRequestError:
                time.sleep(.5)
                continue
            count = sum(1 for i in range(0, len(pixels), 3) if pixels[i] > 180 and pixels[i+1] < 80 and pixels[i+2] < 80)
            if count > width * height * 9 // 10: break
            time.sleep(.5)
        if count <= width * height * 9 // 10: raise RuntimeError('OBS did not render the synthetic visual scene')
    finally:
        call(sock, 'SetCurrentProgramScene', {'sceneName': previous})
        call(sock, 'RemoveScene', {'sceneName': created['scene_name']})
    if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
        raise RuntimeError('OBS output active after visual test')
    return {'synthetic_red_pixels': count, 'total_pixels': width * height, 'stream_active': False, 'recording_active': False}


def verify_video_scene(sock, client, port, password, ffmpeg, root):
    """Verify two successive frames from a silent synthetic MP4 in OBS."""
    video = root / 'synthetic-colors.mp4'
    subprocess.run([str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
        'color=c=red:s=64x36:r=10:d=2', '-f', 'lavfi', '-i', 'color=c=blue:s=64x36:r=10:d=2',
        '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]', '-c:v', 'libx264',
        '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(video)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True)
    response = client.post('/api/v1/visual/assets', content=video.read_bytes(),
        headers={'content-type': 'application/octet-stream', 'x-newsrs-title': 'Synthetic OBS video'})
    response.raise_for_status(); asset_id = response.json()['id']
    response = client.post('/api/v1/visual/scenes', json={'name': 'Synthetic video scene',
        'items': [{'asset_id': asset_id, 'duration_seconds': 10}]})
    response.raise_for_status(); scene_id = response.json()['id']
    if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
        raise RuntimeError('OBS output active before video test')
    previous = call(sock, 'GetSceneList')['currentProgramSceneName']
    response = client.post('/api/v1/obs/create-visual-scene', json={'port': port, 'password': password,
        'visual_scene_id': scene_id, 'operation_id': str(uuid4()), 'page_port': 18765})
    response.raise_for_status(); created = response.json()
    if created.get('outcome') != 'created': raise RuntimeError('NewsRS could not create the OBS video scene')
    seen = set(); maxima = {'red': 0, 'blue': 0}
    try:
        call(sock, 'SetCurrentProgramScene', {'sceneName': created['scene_name']})
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and len(seen) < 2:
            try: pixels = screenshot_pixels(sock, created['input_name'], ffmpeg)
            except ObsRequestError:
                time.sleep(.5); continue
            red = sum(1 for i in range(0, len(pixels), 3) if pixels[i] > 160 and pixels[i+1] < 90 and pixels[i+2] < 90)
            blue = sum(1 for i in range(0, len(pixels), 3) if pixels[i+2] > 160 and pixels[i] < 90 and pixels[i+1] < 90)
            maxima['red'] = max(maxima['red'], red); maxima['blue'] = max(maxima['blue'], blue)
            if red > 64 * 36 * 9 // 10: seen.add('red')
            if blue > 64 * 36 * 9 // 10: seen.add('blue')
            time.sleep(.4)
        if seen != {'red', 'blue'}: raise RuntimeError(f'OBS video frames missing: {maxima}')
    finally:
        call(sock, 'SetCurrentProgramScene', {'sceneName': previous})
        call(sock, 'RemoveScene', {'sceneName': created['scene_name']})
    if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
        raise RuntimeError('OBS output active after video test')
    return {'red_pixels': maxima['red'], 'blue_pixels': maxima['blue'], 'total_pixels': 64 * 36,
            'stream_active': False, 'recording_active': False}


def prepare_newsrs_playlist(client, root):
    from synthetic_restore_fixture import populate
    data = Path(os.environ['NEWSRS_DATA_DIR']).resolve(strict=True)
    if data != root / 'data': raise RuntimeError('Unexpected test data directory')
    fixture = populate(data, audio_seconds=20, intro_seconds=6 if os.environ.get('NEWSRS_OBS_BRIDGE_ONLY') == 'true' else 0)
    track_id = fixture['audio_id']
    response = client.post(f'/api/v1/tracks/{track_id}/decisions', json={'decision': 'approved', 'expected_sequence': 0})
    response.raise_for_status()
    response = client.post('/api/v1/playlist/entries', json={'artifact_id': track_id, 'expected_revision': 0})
    response.raise_for_status()
    first_entry = response.json()['entries'][0]['id']
    if os.environ.get('NEWSRS_OBS_BRIDGE_ONLY') == 'true':
        from newsrs.db import create_sqlite_engine
        from newsrs.job_queue import JobQueue
        engine = create_sqlite_engine(data / 'newsrs.sqlite3')
        try:
            jobs = JobQueue(engine)
            lease = jobs.claim()
            if lease is None or lease.job.id != fixture['queued_id']:
                raise RuntimeError('Second synthetic track job unavailable')
            path = data / 'music-artifacts' / f'{lease.job.id}.wav'
            frames = 12 * 48000
            with wave.open(str(path), 'wb') as output:
                output.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
                output.writeframes(b''.join(struct.pack('<hh', *(int(6000 * math.sin(2 * math.pi * frequency * i / 48000))
                    for frequency in (1200, 1320))) for i in range(frames)))
            audio = path.read_bytes()
            jobs.finish_artifact(lease.job.id, lease.token, hashlib.sha256(audio).hexdigest(),
                {'bytes':len(audio), 'frames':frames, 'sample_rate':48000, 'channels':2, 'sample_width':2})
        finally:
            engine.dispose()
        client.post(f"/api/v1/tracks/{fixture['queued_id']}/decisions", json={'decision':'approved', 'expected_sequence':0}).raise_for_status()
        client.post('/api/v1/playlist/entries', json={'artifact_id':fixture['queued_id'], 'expected_revision':1}).raise_for_status()
    repeat = client.put('/api/v1/playlist/rules', json={'repeat':True, 'skip_invalid':False, 'expected_revision':0})
    repeat.raise_for_status()
    return first_entry


def verify_newsrs_playlist_audio(sock, client, root, ffmpeg, bitcrush, port, password):
    """Record an approved NewsRS playlist entry through a toggled VST2 effect."""
    entry_id = prepare_newsrs_playlist(client, root)
    audio_url = f'http://127.0.0.1:18765/api/v1/playlist/entries/{entry_id}/audio'
    scene = call(sock, 'GetSceneList')['currentProgramSceneName']
    existing = 'NewsRS synthetic Windows tone'
    source = 'NewsRS synthetic playlist audio'
    if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
        raise RuntimeError('OBS output active before playlist test')
    call(sock, 'SetInputMute', {'inputName': existing, 'inputMuted': True})
    created = False; recording = False; stopped = None
    try:
        call(sock, 'CreateInput', {'sceneName': scene, 'inputName': source, 'inputKind': 'ffmpeg_source',
            'inputSettings': {'is_local_file': False, 'input': audio_url, 'input_format': 'wav',
                              'looping': True, 'restart_on_activate': True}, 'sceneItemEnabled': True})
        created = True
        call(sock, 'SetInputAudioMonitorType', {'inputName': source, 'monitorType': 'OBS_MONITORING_TYPE_NONE'})
        call(sock, 'CreateSourceFilter', {'sourceName': source, 'filterName': 'NewsRS test bitcrusher',
             'filterKind': 'vst_filter', 'filterSettings': {'plugin_path': str(bitcrush)}})
        call(sock, 'SetSourceFilterEnabled', {'sourceName': source, 'filterName': 'NewsRS test bitcrusher', 'filterEnabled': False})
        for _ in range(100):
            if call(sock, 'GetMediaInputStatus', {'inputName': source}).get('mediaState') == 'OBS_MEDIA_STATE_PLAYING': break
            time.sleep(.2)
        else: raise RuntimeError('OBS did not play NewsRS playlist audio')
        call(sock, 'StartRecord'); recording = True
        for _ in range(50):
            if call(sock, 'GetRecordStatus')['outputActive']: break
            time.sleep(.2)
        else: raise RuntimeError('OBS playlist recording did not start')
        time.sleep(4)
        toggle_product(client, port, password, True, source)
        time.sleep(4)
        toggle_product(client, port, password, False, source)
        time.sleep(4)
        stopped = call(sock, 'StopRecord'); recording = False
    finally:
        if recording and call(sock, 'GetRecordStatus')['outputActive']:
            call(sock, 'StopRecord')
        if created: call(sock, 'RemoveInput', {'inputName': source})
        call(sock, 'SetInputMute', {'inputName': existing, 'inputMuted': False})
    for _ in range(60):
        if not call(sock, 'GetRecordStatus')['outputActive']: break
        time.sleep(.2)
    else: raise RuntimeError('OBS playlist recording did not stop')
    if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
        raise RuntimeError('OBS output active after playlist test')
    path = Path(stopped['outputPath']).resolve(strict=True)
    if path.parent != (root/'recordings').resolve() or path.stat().st_size > 100 * 1024 * 1024:
        raise RuntimeError('Unexpected playlist recording')
    decoded = subprocess.run([str(ffmpeg), '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:a:0',
                              '-ac', '2', '-ar', '48000', '-f', 's16le', '-'], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True).stdout
    if not 10 * 48000 * 4 <= len(decoded) <= 20 * 48000 * 4 or len(decoded) % 4: raise RuntimeError('Playlist recording has unexpected duration')
    values = struct.unpack('<' + str(len(decoded) // 2) + 'h', decoded)
    def strength(start, channel, frequency):
        samples = values[start * 48000 * 2 + channel:(start + 1) * 48000 * 2:2]
        real = sum(value * math.cos(2 * math.pi * frequency * i / 48000) for i, value in enumerate(samples))
        imag = sum(value * math.sin(2 * math.pi * frequency * i / 48000) for i, value in enumerate(samples))
        return math.hypot(real, imag) / len(samples) / 32768
    windows = [{'hz440': strength(start, 1, 440), 'hz660': strength(start, 1, 660)} for start in (2, 6, 10)]
    if not (windows[0]['hz660'] > .01 and windows[0]['hz660'] > 3 * windows[0]['hz440']
            and windows[1]['hz440'] > .01 and windows[1]['hz440'] > 3 * windows[1]['hz660']
            and windows[2]['hz660'] > .01 and windows[2]['hz660'] > 3 * windows[2]['hz440']):
        raise RuntimeError('Playlist effect did not show dry / wet / dry changes: '+json.dumps(windows))
    return {'vst2_dry_wet_dry_verified': True, 'controlled_by_newsrs_backend': True,
            'right_channel_frequency_strengths': windows, 'decoded_seconds': len(decoded) / (48000 * 4),
            'stream_active': False, 'recording_active': False}


def verify_installed_live_bridge(sock, client, root, ffmpeg, *, test_skip=False, test_invalidation=False, observe_transport=False):
    """Record installed bridge output in the disposable OBS instance."""
    source = 'NewsRS synthetic live bridge'
    existing = 'NewsRS synthetic Windows tone'
    recording = created = rejected = rules_changed = False
    rejected_track = None
    relay = None
    try:
        if test_skip and test_invalidation: raise ValueError('Choose one transition')
        if test_invalidation:
            changed = client.put('/api/v1/playlist/rules', json={'repeat':True, 'skip_invalid':True, 'expected_revision':1})
            changed.raise_for_status(); rules_changed = True
        response = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True, 'ffmpeg_path':str(ffmpeg)})
        response.raise_for_status()
        value = response.json()
        if value.get('status') != 'running' or type(value.get('port')) is not int:
            raise RuntimeError('Invalid installed bridge readiness')
        source_port = value['port']
        if observe_transport:
            scenario = 'skip' if test_skip else 'invalidation' if test_invalidation else 'baseline'
            relay = LoopbackRelay(source_port, root / f'observed-windows-synthetic-{scenario}.ts')
            relay.start()
            source_port = relay.port
        if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
            raise RuntimeError('Unexpected active OBS output')
        call(sock, 'SetRecordDirectory', {'recordDirectory':str(root / 'recordings')})
        if Path(call(sock, 'GetRecordDirectory')['recordDirectory']).resolve() != (root / 'recordings').resolve():
            raise RuntimeError('Unexpected OBS recording directory')
        scene = call(sock, 'GetSceneList')['currentProgramSceneName']
        call(sock, 'SetInputMute', {'inputName': existing, 'inputMuted': True})
        created_input = call(sock, 'CreateInput', {'sceneName': scene, 'inputName': source, 'inputKind': 'ffmpeg_source',
             'inputSettings': {'is_local_file':False, 'input':f"http://127.0.0.1:{source_port}/live/audio.ts",
                               'input_format':'mpegts', 'ffmpeg_options':'probesize=32768 analyzeduration=0',
                               'restart_on_activate':True, 'close_when_inactive':True}, 'sceneItemEnabled':False})
        created = True
        call(sock, 'SetInputAudioMonitorType', {'inputName':source, 'monitorType':'OBS_MONITORING_TYPE_NONE'})
        call(sock, 'SetInputMute', {'inputName':source, 'inputMuted':False})
        call(sock, 'SetInputVolume', {'inputName':source, 'inputVolumeMul':1.0})
        call(sock, 'StartRecord'); recording = True
        for _ in range(50):
            if call(sock, 'GetRecordStatus')['outputActive']: break
            time.sleep(.2)
        else: raise RuntimeError('OBS recording did not start')
        call(sock, 'SetSceneItemEnabled', {'sceneName':scene, 'sceneItemId':created_input['sceneItemId'], 'sceneItemEnabled':True})
        for _ in range(100):
            if call(sock, 'GetMediaInputStatus', {'inputName':source}).get('mediaState') == 'OBS_MEDIA_STATE_PLAYING': break
            time.sleep(.2)
        else: raise RuntimeError('OBS did not play the installed live bridge')
        time.sleep(5)
        playlist_check = client.get('/api/v1/obs/hls-bridge/check-playlist')
        if playlist_check.status_code != 200 or playlist_check.json().get('state') != 'ready':
            raise RuntimeError('Playlist check failed during live playback')
        if test_skip or test_invalidation:
            time.sleep(3)
            rows = client.get('/api/v1/playlist').json()['entries']
            playback = client.get('/api/v1/obs/hls-bridge/live-control').json()
            if len(rows) != 2 or playback.get('state') != 'playing' or playback.get('entry_id') != rows[0]['id']:
                raise RuntimeError('First track was not active before transition')
            if test_skip:
                payload = {'playback_id':playback['playback_id']}
                if client.post('/api/v1/obs/hls-bridge/live-skip', json=payload).json() != {'state':'accepted'}:
                    raise RuntimeError('Skip was not accepted')
                if client.post('/api/v1/obs/hls-bridge/live-skip', json=payload).json() != {'state':'changed'}:
                    raise RuntimeError('Stale skip was not rejected')
            else:
                rejected_track = rows[0]['artifact_id']
                decision = client.post(f'/api/v1/tracks/{rejected_track}/decisions', json={'decision':'rejected', 'expected_sequence':1})
                decision.raise_for_status(); rejected = True
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    state = client.get('/api/v1/obs/hls-bridge/live-status').json()
                    if state.get('entry_id') == rows[1]['id'] and state.get('last_skipped_entry_id') == rows[0]['id']: break
                    time.sleep(.25)
                else: raise RuntimeError('Invalidated track did not transition to the next entry')
            # Keep the original first-20-second acceptance window while also
            # observing whether a delayed skip eventually reaches OBS.
            time.sleep(32)
        else:
            time.sleep(20)
        status_connection = http.client.HTTPConnection('127.0.0.1', value['port'], timeout=4)
        try:
            status_connection.request('GET', '/live/status')
            status_response = status_connection.getresponse()
            bridge_status = json.loads(status_response.read(8192))
        finally:
            status_connection.close()
        stopped = call(sock, 'StopRecord'); recording = False
        for _ in range(60):
            if not call(sock, 'GetRecordStatus')['outputActive']: break
            time.sleep(.2)
        else: raise RuntimeError('OBS recording did not stop')
        transport = None
        if relay is not None:
            call(sock, 'SetSceneItemEnabled', {'sceneName':scene, 'sceneItemId':created_input['sceneItemId'], 'sceneItemEnabled':False})
            relay.finish()
            decoded_transport = subprocess.run([str(ffmpeg), '-nostdin', '-v', 'error', '-f', 'mpegts', '-i', str(relay.capture),
                '-ac', '2', '-ar', '48000', '-f', 's16le', 'pipe:1'], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=False)
            samples = struct.iter_unpack('<h', decoded_transport.stdout) if len(decoded_transport.stdout) % 2 == 0 else ()
            transport = {'bytes_sent':relay.sent_bytes, 'decoded_bytes':len(decoded_transport.stdout),
                         'peak':max((abs(sample[0]) for sample in samples), default=0), 'decoder_exit':decoded_transport.returncode}
            print('Observed synthetic transport: ' + json.dumps(transport), flush=True)
        path = Path(stopped['outputPath']).resolve(strict=True)
        if path.parent != (root / 'recordings').resolve() or path.stat().st_size > 100 * 1024 * 1024:
            raise RuntimeError('Unexpected recording')
        pcm = subprocess.run([str(ffmpeg), '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:a:0',
            '-ac', '2', '-ar', '48000', '-f', 's16le', '-'], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True).stdout
        if len(pcm) < 20 * 48000 * 4 or len(pcm) % 4: raise RuntimeError('Recording audio is too short')
        def strength(start, channel, frequency, audio=pcm):
            samples = struct.unpack('<96000h', audio[start * 48000 * 4:(start + 1) * 48000 * 4])[channel::2]
            return math.hypot(*(sum(value * fn(2 * math.pi * frequency * index / 48000)
                                    for index, value in enumerate(samples)) for fn in (math.cos, math.sin))) / len(samples)
        if transport is not None:
            # These are decoded transport positions, not aligned OBS record times.
            recorded_pcm = decoded_transport.stdout
            markers = {'intro':[], 'second':[]}
            for start in range(min(len(recorded_pcm) // (48000 * 4), 35)):
                for label, left, right in (('intro', 880, 990), ('second', 1200, 1320)):
                    values = [strength(start, channel, frequency, recorded_pcm)
                              for channel in (0, 1) for frequency in (left, right)]
                    if values[0] >= 200 and values[0] >= 3 * values[1] and values[3] >= 200 and values[3] >= 3 * values[2]:
                        markers[label].append(start)
            transport['decoded_marker_windows'] = markers
            print('Observed synthetic transport markers: ' + json.dumps(transport), flush=True)
        matching = []
        intro_matching = []
        second_matching = []
        all_measurements = []
        for start in range(2, 35 if (test_skip or test_invalidation) else 20):
            measurements = [strength(start, channel, frequency) for channel in (0, 1) for frequency in (440, 660)]
            all_measurements.append([round(value, 2) for value in measurements])
            if (measurements[0] >= 200 and measurements[0] >= 3 * measurements[1]
                    and measurements[3] >= 200 and measurements[3] >= 3 * measurements[2]):
                matching.append(start)
            if os.environ.get('NEWSRS_OBS_BRIDGE_ONLY') == 'true':
                intro = [strength(start, channel, frequency) for channel in (0, 1) for frequency in (880, 990)]
                if intro[0] >= 200 and intro[0] >= 3 * intro[1] and intro[3] >= 200 and intro[3] >= 3 * intro[2]:
                    intro_matching.append(start)
                second = [strength(start, channel, frequency) for channel in (0, 1) for frequency in (1200, 1320)]
                if second[0] >= 200 and second[0] >= 3 * second[1] and second[3] >= 200 and second[3] >= 3 * second[2]:
                    second_matching.append(start)
        if not (test_skip or test_invalidation) and len(matching) < 3:
            source_state = {'mute':call(sock, 'GetInputMute', {'inputName':source}),
                            'tracks':call(sock, 'GetInputAudioTracks', {'inputName':source}),
                            'media':call(sock, 'GetMediaInputStatus', {'inputName':source})}
            direct = {'state':'not_checked'}
            try:
                call(sock, 'SetSceneItemEnabled', {'sceneName':scene, 'sceneItemId':created_input['sceneItemId'], 'sceneItemEnabled':False})
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    if client.get('/api/v1/obs/hls-bridge/live-status').json().get('phase') == 'idle': break
                    time.sleep(.2)
                other = http.client.HTTPConnection('127.0.0.1', value['port'], timeout=12)
                try:
                    other.request('GET', '/live/audio.ts')
                    direct_response = other.getresponse()
                    if direct_response.status != 200: raise RuntimeError('Direct listener rejected')
                    direct_bytes = bytearray(); deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        block = direct_response.read1(16384)
                        if not block: break
                        direct_bytes.extend(block)
                finally:
                    other.close()
                result = subprocess.run([str(ffmpeg), '-nostdin', '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
                    '-ac', '2', '-ar', '48000', '-f', 's16le', 'pipe:1'], input=direct_bytes,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=False)
                samples = tuple(struct.iter_unpack('<h', result.stdout)) if len(result.stdout) % 2 == 0 else ()
                direct = {'state':'captured', 'decoded_bytes':len(result.stdout),
                          'peak':max((abs(sample[0]) for sample in samples), default=0), 'encoder_exit':result.returncode}
            except Exception as error:
                direct = {'state':'failed', 'error_type':type(error).__name__}
            raise RuntimeError('OBS recording did not contain expected stereo audio: ' +
                json.dumps({'measurements':all_measurements, 'bridge':bridge_status, 'source':source_state, 'transport':transport, 'direct_after_obs':direct}))
        if not (test_skip or test_invalidation) and os.environ.get('NEWSRS_OBS_BRIDGE_ONLY') == 'true' and (len(intro_matching) < 2 or min(intro_matching) >= min(matching)):
            raise RuntimeError('OBS did not capture enough of the marked intro before the main tone: ' +
                               json.dumps({'intro_windows':intro_matching, 'main_windows':matching, 'bridge':bridge_status}))
        timely_second = [start for start in second_matching if start < 20] if test_skip else second_matching
        if (test_skip or test_invalidation) and (len(intro_matching) < 2 or len(timely_second) < 3 or min(intro_matching) >= min(timely_second)):
            raise RuntimeError('OBS did not record the expected transition: ' +
                               json.dumps({'intro_windows':intro_matching, 'second_windows':second_matching,
                                           'timely_second_windows':timely_second, 'bridge':bridge_status}))
        stopped_bridge = client.post('/api/v1/obs/hls-bridge/stop')
        if stopped_bridge.status_code != 200 or stopped_bridge.json().get('status') != 'stopped':
            raise RuntimeError('Installed bridge did not stop')
        return {'installed_bridge':True, 'started_via_api':True, 'obs_recorded_stereo':True,
                'matching_one_second_windows':matching, 'intro_windows':intro_matching,
                'transition_second_windows':second_matching if test_skip or test_invalidation else None, 'stream_active':False}
    finally:
        if recording and call(sock, 'GetRecordStatus')['outputActive']: call(sock, 'StopRecord')
        if created: call(sock, 'RemoveInput', {'inputName':source})
        if relay is not None: relay.close()
        call(sock, 'SetInputMute', {'inputName':existing, 'inputMuted':False})
        client.post('/api/v1/obs/hls-bridge/stop')
        if rejected:
            client.post(f'/api/v1/tracks/{rejected_track}/decisions', json={'decision':'approved', 'expected_sequence':2}).raise_for_status()
        if rules_changed:
            client.put('/api/v1/playlist/rules', json={'repeat':True, 'skip_invalid':False, 'expected_revision':2}).raise_for_status()


def record_audio(sock, root, process, bitcrush, ffmpeg, client, port, password):
    source = 'NewsRS synthetic Windows tone'
    call(sock, 'SetSourceFilterEnabled', {'sourceName': source, 'filterName': 'NewsRS VST2', 'filterEnabled': False})
    call(sock, 'CreateSourceFilter', {'sourceName': source, 'filterName': 'NewsRS test bitcrusher',
         'filterKind': 'vst_filter', 'filterSettings': {'plugin_path': str(bitcrush)}})
    if not module_loaded(process.pid, bitcrush.resolve()):
        raise RuntimeError('OBS did not load the bitcrusher DLL')
    def set_filter(enabled):
        call(sock, 'SetSourceFilterEnabled', {'sourceName': source, 'filterName': 'NewsRS test bitcrusher', 'filterEnabled': enabled})
        actual = call(sock, 'GetSourceFilter', {'sourceName': source, 'filterName': 'NewsRS test bitcrusher'})
        if actual.get('filterEnabled') is not enabled:
            raise RuntimeError('Bitcrusher state did not match')
    set_filter(False)
    call(sock, 'SetInputAudioMonitorType', {'inputName': source, 'monitorType': 'OBS_MONITORING_TYPE_NONE'})
    call(sock, 'SetVideoSettings', {'baseWidth': 640, 'baseHeight': 360, 'outputWidth': 640,
         'outputHeight': 360, 'fpsNumerator': 15, 'fpsDenominator': 1})
    for section, name, value in [('Output', 'Mode', 'Simple'), ('SimpleOutput', 'RecQuality', 'Small'),
                                 ('SimpleOutput', 'RecEncoder', 'x264'), ('SimpleOutput', 'RecFormat2', 'mkv')]:
        call(sock, 'SetProfileParameter', {'parameterCategory': section, 'parameterName': name, 'parameterValue': value})
    output = root / 'recordings'
    if not output.is_dir():
        raise RuntimeError('Test recording directory was not prepared')
    call(sock, 'SetRecordDirectory', {'recordDirectory': str(output)})
    if Path(call(sock, 'GetRecordDirectory')['recordDirectory']).resolve() != output.resolve():
        raise RuntimeError('Unexpected test recording directory')
    if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
        raise RuntimeError('Unexpected active output before recording')
    recording = False
    stopped = None
    try:
        call(sock, 'StartRecord')
        recording = True
        for _ in range(50):
            if call(sock, 'GetRecordStatus')['outputActive']:
                break
            time.sleep(.2)
        else:
            raise RuntimeError('Synthetic recording did not start')
        time.sleep(4)
        toggle_product(client, port, password, True)
        time.sleep(4)
        toggle_product(client, port, password, False)
        time.sleep(4)
    finally:
        if recording and call(sock, 'GetRecordStatus')['outputActive']:
            stopped = call(sock, 'StopRecord')
    for _ in range(60):
        if not call(sock, 'GetRecordStatus')['outputActive']:
            break
        time.sleep(.2)
    else:
        raise RuntimeError('Synthetic recording did not stop')
    path = Path(stopped['outputPath']).resolve(strict=True)
    if path.parent != output.resolve() or not path.is_file() or path.stat().st_size > 100 * 1024 * 1024:
        raise RuntimeError('Unexpected synthetic recording')
    decoded = subprocess.run([str(ffmpeg), '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:a:0',
                              '-ac', '2', '-ar', '48000', '-f', 's16le', '-'], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True)
    if len(decoded.stdout) % 4 or not 10 * 48000 * 4 <= len(decoded.stdout) <= 20 * 48000 * 4:
        raise RuntimeError('Unexpected decoded stereo duration')
    values = struct.unpack('<' + str(len(decoded.stdout) // 2) + 'h', decoded.stdout)
    def strength(start, channel, frequency):
        samples = values[start * 48000 * 2 + channel:(start + 1) * 48000 * 2:2]
        if len(samples) != 48000:
            raise RuntimeError('Incomplete audio window')
        real = sum(value * math.cos(2 * math.pi * frequency * i / 48000) for i, value in enumerate(samples))
        imag = sum(value * math.sin(2 * math.pi * frequency * i / 48000) for i, value in enumerate(samples))
        return math.hypot(real, imag) / len(samples) / 32768
    # MaBitcrush has one input and two outputs. Its right output therefore
    # follows the left 440 Hz source instead of the dry right 660 Hz source.
    windows = []
    for start in (2, 6, 10):
        windows.append({'hz440': strength(start, 1, 440), 'hz660': strength(start, 1, 660)})
    if not (windows[0]['hz660'] > windows[0]['hz440'] * 3 and windows[0]['hz660'] > .01
            and windows[1]['hz440'] > windows[1]['hz660'] * 3 and windows[1]['hz440'] > .01
            and windows[2]['hz660'] > windows[2]['hz440'] * 3 and windows[2]['hz660'] > .01):
        raise RuntimeError('Recorded audio did not show expected dry / wet / dry changes: ' + json.dumps(windows))
    return {'audio_dry_wet_dry_verified': True, 'controlled_by_newsrs_backend': True,
            'right_channel_frequency_strengths': windows,
            'decoded_seconds': len(decoded.stdout) / (4 * 48000), 'recording_stopped': True}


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
    bitcrush = root / 'MaBitcrush-vst.dll'
    ffmpeg = root / 'ffmpeg.exe'
    if not obs.is_file() or not plugin.is_file() or digest(plugin) != PLUGIN_SHA:
        raise RuntimeError('Expected OBS or verified VST2 effect is missing')
    if not bitcrush.is_file() or digest(bitcrush) != BITCRUSH_SHA or not ffmpeg.is_file() or digest(ffmpeg) != FFMPEG_SHA:
        raise RuntimeError('Expected verified audio test files are missing')
    # The workflow verifies the official OBS archive before extraction. This
    # sentinel prevents the test from running outside that prepared directory.
    if (root / 'verified-obs-archive.sha256').read_text().strip() != OBS_SHA:
        raise RuntimeError('OBS archive verification is missing')
    from newsrs.windows_files import create_private_directory, hold_directory
    with hold_directory(root): create_private_directory(root / 'data')
    print('Windows encoder pipe verified: '+json.dumps(verify_windows_encoder_pipe(ffmpeg)),flush=True)
    portable = root / 'obs'
    (portable / 'portable_mode.txt').write_text('')
    config = portable / 'config/obs-studio'
    if config.exists():
        raise RuntimeError('OBS profile was not fresh')
    (config / 'plugin_config/obs-websocket').mkdir(parents=True)
    (config / 'user.ini').write_text('[General]\nFirstRun=true\n')
    output = root / 'recordings'
    output.mkdir()
    profile = config / 'basic/profiles/Untitled'
    profile.mkdir(parents=True)
    (profile / 'basic.ini').write_text(
        '[General]\nName=Untitled\n[Output]\nMode=Simple\n[SimpleOutput]\n'
        f'FilePath={output}\nRecQuality=Small\nRecEncoder=x264\nRecAudioEncoder=aac\n'
        'RecTracks=1\nRecFormat2=mkv\n')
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
                version = wait_until_ready(sock)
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
                with installed_product(runner, root) as client:
                    capabilities = client.get('/api/v1/obs/hls-bridge/capabilities')
                    if capabilities.status_code != 200 or capabilities.json() != {'available': True, 'platform':'windows'}:
                        raise RuntimeError('Windows bridge availability was not reported correctly')
                    if os.environ.get('NEWSRS_OBS_BRIDGE_ONLY') == 'true':
                        prepare_newsrs_playlist(client, root)
                        audio = visual = video = playlist_audio = None
                    else:
                        audio = record_audio(sock, root, process, bitcrush, ffmpeg, client, port, password)
                        visual = verify_visual_scene(sock, client, port, password, ffmpeg)
                        print('Visual scene verified: ' + json.dumps(visual), flush=True)
                        video = verify_video_scene(sock, client, port, password, ffmpeg, root)
                        print('Video scene verified: ' + json.dumps(video), flush=True)
                        playlist_audio = verify_newsrs_playlist_audio(sock, client, root, ffmpeg, bitcrush, port, password)
                        print('Playlist VST2 audio verified: ' + json.dumps(playlist_audio), flush=True)
                    live_bridge = verify_installed_live_bridge(sock, client, root, ffmpeg,
                        observe_transport=os.environ.get('NEWSRS_OBS_OBSERVE_TRANSPORT') == 'true')
                    print('Installed live bridge in OBS: ' + json.dumps(live_bridge), flush=True)
                    if os.environ.get('NEWSRS_OBS_BRIDGE_ONLY') == 'true':
                        skip_bridge = verify_installed_live_bridge(sock, client, root, ffmpeg, test_skip=True,
                            observe_transport=os.environ.get('NEWSRS_OBS_OBSERVE_TRANSPORT') == 'true')
                        print('Installed bridge skip in OBS: ' + json.dumps(skip_bridge), flush=True)
                        invalidated = verify_installed_live_bridge(sock, client, root, ffmpeg, test_invalidation=True)
                        print('Installed bridge invalidation in OBS: ' + json.dumps(invalidated), flush=True)
                    bridge_ui = browser_windows_bridge(root, ffmpeg, client)
                    print('Installed Windows bridge UI: ' + json.dumps(bridge_ui), flush=True)
                    if os.environ.get('NEWSRS_OBS_BRIDGE_ONLY') != 'true':
                        browser_toggle_effect(root, sock, port, password)
                call(sock, 'RemoveInput', {'inputName': 'NewsRS synthetic Windows tone'})
                if call(sock, 'GetStreamStatus')['outputActive'] or call(sock, 'GetRecordStatus')['outputActive']:
                    raise RuntimeError('Unexpected active output after test')
                print(json.dumps({'ok': True, 'obs_version': version['obsVersion'],
                    'websocket_version': version['obsWebSocketVersion'], 'vst2_module_loaded': True,
                    'plugin_sha256': PLUGIN_SHA, 'filter_states': states, 'synthetic_media_playing': True,
                    'stream_active': False, 'recording_active': False, 'temporary_source_removed': True,
                    'installed_newsrs_http': True, 'browser_toggled_vst2': audio is not None, 'browser_password_cleared': audio is not None,
                    'audio': audio, 'visual': visual, 'video': video, 'playlist_audio': playlist_audio, 'live_bridge': live_bridge, 'bridge_ui': bridge_ui}))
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
