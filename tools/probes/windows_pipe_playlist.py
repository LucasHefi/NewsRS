#!/usr/bin/env python3
"""Disposable Windows experiment: scoped playlist ASGI calls over a named pipe.

The ASGI transport is in-process; only the test client communicates over the pipe.
This is not a production pipe server or a replacement for its security design.
"""
import base64
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import sysconfig
import tempfile
import struct
import threading
import time
import wave

if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
        or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
    raise SystemExit('Use only a disposable GitHub-hosted Windows runner.')

import win32api
import win32con
import win32file
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend' / 'newsrs'))
from newsrs.pipe_framing import read_frame, write_frame
from newsrs.windows_pipe_peer import require_pipe_peer
from newsrs.windows_audio_pipe_client import AudioPipeClient
from newsrs.windows_audio_pipe_wave import verified_wave
from newsrs.windows_audio_pipe_server import WindowsAudioPipeServer
from newsrs.windows_process_job import WindowsProcessJob
from sandbox_playback_lease import PipePlaybackLease
from sandbox_hls_bridge import HlsServer

LIMIT = 16384


def read_exact(handle, size):
    result = bytearray()
    while len(result) < size:
        _, data = win32file.ReadFile(handle, size - len(result))
        if not data:
            raise RuntimeError('Pipe ended early')
        result.extend(data)
    return bytes(result)


def receive(handle):
    return read_frame(lambda size: win32file.ReadFile(handle, size)[1])


def send(handle, value):
    def write(data):
        error, written = win32file.WriteFile(handle, data)
        if error:
            raise OSError('Windows pipe write did not complete')
        return written
    write_frame(write, value)


def client():
    if sys.stdin.buffer.readline(7) != b'start\n':
        raise RuntimeError('Missing cooperative start signal')
    cfg = json.loads(sys.stdin.readline())
    pipe = win32file.CreateFile(cfg['name'], win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                0, None, win32con.OPEN_EXISTING, 0, None)
    try:
        if read_exact(pipe, 1) != b'R':
            raise RuntimeError('Unexpected server identity')
        require_pipe_peer(int(pipe), cfg['server_handle'], peer='server')
        def write_bytes(data):
            error, written = win32file.WriteFile(pipe, data)
            if error: raise OSError('Windows pipe write did not complete')
            return written
        api = AudioPipeClient(lambda size: win32file.ReadFile(pipe, size)[1], write_bytes)
        results = []
        requests = [
            ({}, False), ({'authorization': 'Bearer ' + cfg['audio']}, False),
            ({'authorization': 'Bearer ' + cfg['playlist']}, False),
            ({'authorization': 'Bearer ' + cfg['playlist'], 'origin': 'http://example.invalid'}, False),
            ({}, True), ({'authorization': 'Bearer ' + cfg['playlist']}, True),
            ({'authorization': 'Bearer ' + cfg['audio']}, True),
            ({'authorization': 'Bearer ' + cfg['audio'], 'range': 'bytes=0-31'}, True),
        ]
        for headers, audio_request in requests:
            digest = hashlib.sha256()
            size = chunks = 0
            small_body = bytearray()
            def consume(content):
                nonlocal size, chunks
                digest.update(content); size += len(content); chunks += 1
                if len(small_body) <= LIMIT: small_body.extend(content)
            request = {'headers': headers, 'operation': 'audio', 'entry_id': cfg['entry']} if audio_request else {'headers': headers, 'operation': 'playlist'}
            response = api.request(request, consume)
            result = {'status': response.status}
            if audio_request and response.status in (200, 206):
                result.update(size=size, sha256=digest.hexdigest(), chunks=chunks)
            else:
                if len(small_body) > LIMIT: raise RuntimeError('Unexpectedly large JSON response')
                result['body'] = json.loads(small_body)
            results.append(result)
        if (results[6].get('sha256') != cfg['sha256'] or results[6].get('size') != cfg['size']
                or results[7].get('sha256') != cfg['range_sha256'] or results[7].get('size') != 32):
            raise RuntimeError('Transferred audio did not match the fixture')
        def json_request(operation, token, body=None):
            message = {'operation': operation, 'headers': {'authorization': 'Bearer ' + token}}
            if body is not None: message['body'] = body
            data = bytearray()
            def consume(chunk):
                data.extend(chunk)
                if len(data) > LIMIT: raise RuntimeError('Unexpected large JSON result')
            response = api.request(message, consume)
            if response.status != 200: raise RuntimeError('Scoped request failed: ' + operation)
            return json.loads(data)
        rules = json_request('rules', cfg['playlist'])
        if not isinstance(rules.get('repeat'), bool): raise RuntimeError('Invalid playlist rules')
        lease = PipePlaybackLease(api, cfg['playback'])
        lease.acquire()
        lease.report(cfg['entry'])
        if [item['id'] for item in results[2]['body']['entries']] != [cfg['entry'], cfg['entry2']]:
            raise RuntimeError('Unexpected synthetic playlist order')
        pcm = bytearray()
        for entry_id in (cfg['entry'], cfg['entry2']):
            with verified_wave(api, entry_id, cfg['audio'], 6 * 48000) as wav:
                while block := wav.readframes(8192): pcm.extend(block)
        ffmpeg = Path(os.environ['RUNNER_TEMP']) / 'newsrs-pipe-ffmpeg.exe'
        if (not ffmpeg.is_file() or hashlib.sha256(ffmpeg.read_bytes()).hexdigest()
                != '2ce797a0f88d7f067180338fb227f7b1928ea727bd9a4d7a1d022f7c52af71a3'):
            raise RuntimeError('Pinned test encoder is unavailable')
        encoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', 'pipe:0',
                                  '-c:a', 'aac', '-b:a', '128k', '-f', 'mpegts', 'pipe:1'],
                                 input=pcm, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=True).stdout
        decoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
                                  '-f', 's16le', '-ac', '2', '-ar', '48000', 'pipe:1'],
                                 input=encoded, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=True).stdout
        if len(decoded) < 11 * 48000 * 4: raise RuntimeError('Encoded audio is unexpectedly short')
        def strength(start_seconds, frequency, channel):
            samples = struct.unpack('<96000h', decoded[start_seconds * 48000 * 4:(start_seconds + 1) * 48000 * 4])
            real = imag = 0.0
            for index in range(48000):
                angle = 2 * math.pi * frequency * index / 48000
                real += samples[index * 2 + channel] * math.cos(angle); imag += samples[index * 2 + channel] * math.sin(angle)
            return math.hypot(real, imag)
        def stereo_tracks_present():
            return all(strength(start, expected, channel) > 100000 and
                       strength(start, expected, channel) > 10 * strength(start, other, channel)
                       for start, expected, other, channel in ((2, 440, 880, 0), (2, 660, 990, 1),
                                                                (8, 880, 440, 0), (8, 990, 660, 1)))
        if not stereo_tracks_present():
            raise RuntimeError('Two synthetic tracks did not reach the encoder in order')
        reference_levels = [strength(2, 440, 0), strength(2, 660, 1)]
        results[0]['two_verified_tracks_encoded_in_order'] = True
        lease.close()
        live = HlsServer(0, None, cfg['audio'], cfg['playlist'], ffmpeg, playback_token=cfg['playback'])
        live.pipe_client = api
        if cfg.get('vst') is not None:
            from newsrs.windows_live_vst3 import WindowsLiveEffect
            from newsrs.windows_yue_inputs import ExpectedInput
            info = cfg['vst']
            host = ExpectedInput(Path(info['host']), info['host_size'], info['host_sha256'])
            plugin = ExpectedInput(Path(info['plugin']), info['plugin_size'], info['plugin_sha256'])
            live.effect_client = WindowsLiveEffect(host, plugin, info['class_id'],
                parameters=info.get('parameters'), plugin_bundle=Path(info['bundle']) if info.get('bundle') else None)
            live.live_effect_status = {'state':'ready', 'latency_frames':None, 'clipped_samples':0}
        live_thread = threading.Thread(target=live.serve_forever, daemon=True)
        live_thread.start()
        connection = http.client.HTTPConnection('127.0.0.1', live.server_port, timeout=35)
        try:
            connection.request('GET', '/live/audio.ts')
            response = connection.getresponse()
            if response.status != 200: raise RuntimeError('Live player did not start')
            live_data = bytearray()
            deadline = time.monotonic() + 14
            effect_active = False
            while time.monotonic() < deadline:
                block = response.read1(16384)
                if not block: raise RuntimeError('Live player ended early')
                live_data.extend(block)
                state = live.effect_snapshot()
                if cfg.get('vst') is not None and state.get('state') == 'active' and state.get('latency_frames') == cfg['vst']['latency']:
                    effect_active = True
        finally:
            connection.close()
            live.stopping.set()
            live.shutdown()
            if not live.live_done.wait(15): raise RuntimeError('Live player did not stop')
            live.server_close()
            live_thread.join(timeout=5)
        decoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
                                  '-f', 's16le', '-ac', '2', '-ar', '48000', 'pipe:1'],
                                 input=live_data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=True).stdout
        if len(decoded) < 9 * 48000 * 4 or not stereo_tracks_present():
            raise RuntimeError('Live player did not encode both tracks in order')
        if cfg.get('vst') is not None:
            if not effect_active or live.effect_client.active or live.effect_snapshot().get('state') == 'failed':
                raise RuntimeError('Live VST3 effect was not active or did not stop cleanly')
            results[0]['live_player_vst3_active'] = True
            if cfg['vst'].get('bundle'):
                ratios = [strength(2, frequency, channel) / reference_levels[channel]
                          for channel, frequency in enumerate((440, 660))]
                if not all(0.05 < value < 4 and abs(value - 1) > .03 for value in ratios):
                    raise RuntimeError('Real effect did not measurably change both channels')
                results[0]['real_vst_level_ratios'] = ratios
        results[0]['live_player_two_tracks'] = True
        if cfg.get('faults'):
            import win32event
            from newsrs.windows_live_vst3 import WindowsLiveEffect
            from newsrs.windows_yue_inputs import ExpectedInput
            checked = []
            for info in cfg['faults']:
                host = ExpectedInput(Path(info['host']), info['host_size'], info['host_sha256'])
                plugin = ExpectedInput(Path(info['plugin']), info['plugin_size'], info['plugin_sha256'])
                class TrackedEffect(WindowsLiveEffect):
                    tracked = None
                    def begin(self):
                        super().begin()
                        self.tracked = win32api.OpenProcess(win32con.SYNCHRONIZE, False,
                                                            self._effect.effect._native_pid)
                broken = HlsServer(0, None, cfg['audio'], cfg['playlist'], ffmpeg, playback_token=cfg['playback'])
                broken.pipe_client = api
                broken.effect_client = TrackedEffect(host, plugin, info['class_id'])
                broken.live_effect_status = {'state': 'ready', 'latency_frames': None, 'clipped_samples': 0}
                thread = threading.Thread(target=broken.serve_forever, daemon=True)
                thread.start()
                connection = http.client.HTTPConnection('127.0.0.1', broken.server_port, timeout=20)
                started = time.monotonic()
                try:
                    connection.request('GET', '/live/audio.ts')
                    response = connection.getresponse()
                    if response.status != 200: raise RuntimeError('Fault probe did not start')
                    while response.read1(16384):
                        if time.monotonic() - started > 15: raise RuntimeError('Fault probe did not end')
                    if not broken.live_done.wait(10): raise RuntimeError('Fault session did not finish')
                    if (broken.live_status['phase'] != 'failed'
                            or broken.effect_snapshot()['state'] != 'failed'
                            or broken.effect_client.active or broken.effect_client._effect is not None):
                        raise RuntimeError('Fault was not reported and cleaned up')
                    if broken.effect_client.tracked is None or win32event.WaitForSingleObject(broken.effect_client.tracked, 0) != win32event.WAIT_OBJECT_0:
                        raise RuntimeError('Faulted native host termination not confirmed')
                    checked.append(info['kind'])
                finally:
                    connection.close(); broken.stopping.set(); broken.shutdown()
                    broken.live_done.wait(10); broken.server_close(); thread.join(timeout=5)
                    if broken.effect_client.tracked is not None: broken.effect_client.tracked.Close()
            results[0]['live_faults_stopped'] = checked
            recovered = []
            for info in cfg['faults']:
                host = ExpectedInput(Path(info['host']), info['host_size'], info['host_sha256'])
                plugin = ExpectedInput(Path(info['plugin']), info['plugin_size'], info['plugin_sha256'])
                dry = HlsServer(0, None, cfg['audio'], cfg['playlist'], ffmpeg, playback_token=cfg['playback'])
                dry.pipe_client = api
                dry.effect_client = TrackedEffect(host, plugin, info['class_id'])
                dry.effect_on_failure = 'dry'
                dry.live_effect_status = {'state': 'ready', 'latency_frames': None, 'clipped_samples': 0}
                thread = threading.Thread(target=dry.serve_forever, daemon=True)
                thread.start()
                connection = http.client.HTTPConnection('127.0.0.1', dry.server_port, timeout=20)
                live_data = bytearray()
                try:
                    connection.request('GET', '/live/audio.ts')
                    response = connection.getresponse()
                    if response.status != 200: raise RuntimeError('Fallback probe did not start')
                    deadline = time.monotonic() + 14
                    fallback_seen = False
                    while time.monotonic() < deadline:
                        block = response.read1(16384)
                        if not block: raise RuntimeError('Fallback stream ended early')
                        live_data.extend(block)
                        fallback_seen |= dry.effect_snapshot()['state'] == 'fallback'
                    if (not fallback_seen or dry.live_status['phase'] == 'failed'
                            or dry.effect_client.active or dry.effect_client._effect is not None):
                        raise RuntimeError('Failed effect did not enter dry fallback')
                    if dry.effect_client.tracked is None or win32event.WaitForSingleObject(dry.effect_client.tracked, 0) != win32event.WAIT_OBJECT_0:
                        raise RuntimeError('Fallback host termination not confirmed')
                finally:
                    connection.close(); dry.stopping.set(); dry.shutdown()
                    if not dry.live_done.wait(15): raise RuntimeError('Fallback session did not stop')
                    dry.server_close(); thread.join(timeout=5)
                    if dry.effect_client.tracked is not None: dry.effect_client.tracked.Close()
                decoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
                                          '-f', 's16le', '-ac', '2', '-ar', '48000', 'pipe:1'],
                                         input=live_data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         timeout=40, check=True).stdout
                if len(decoded) < 9 * 48000 * 4 or not stereo_tracks_present():
                    raise RuntimeError('Dry fallback did not carry both tracks in stereo')
                recovered.append(info['kind'])
            results[0]['live_faults_dry_stereo'] = recovered
        send(pipe, {'probe': 'live_done'})
        # Disconnect during a subsequent full response. The server must stop
        # writing and release the test session rather than hang.
        send(pipe, {'headers': {'authorization': 'Bearer ' + cfg['audio']}, 'operation': 'audio', 'entry_id': cfg['entry']})
        if receive(pipe)['status'] != 200 or not receive(pipe)['data']:
            raise RuntimeError('Disconnect test did not start streaming')
        pipe.Close(); pipe = None
        print(json.dumps(results), flush=True)
    finally:
        if pipe is not None:
            pipe.Close()


def verify_supervised_bridge(app, audio, playlist, playback, crash_marker=None, vst=None):
    """Run the reusable bridge child in a Windows job with the real pipe."""
    import queue
    server = WindowsAudioPipeServer()
    job = None
    process = None
    listener = None
    connection = None
    try:
        job = WindowsProcessJob()
        owner = win32api.OpenProcess(0x1000 | 0x100000, True, os.getpid())
        try:
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {'handle_list': [int(owner)]}
            bootstrap = ("import runpy,site,sys; site.addsitedir(sys.argv.pop(1)); "
                         "sys.path.insert(0,sys.argv.pop(1)); "
                         "runpy.run_module('newsrs.windows_hls_bridge',run_name='__main__')")
            child_env = {key:value for key, value in os.environ.items()
                         if not key.startswith('NEWSRS_AGENT_') and key != 'NEWSRS_DATA_DIR'}
            process = job.start_cooperative([sys._base_executable, '-I', '-c', bootstrap,
                sysconfig.get_path('purelib'), str(Path(__file__).resolve().parents[2] / 'backend')],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=child_env, close_fds=True, startupinfo=startup)
            config = {'pipe':server.name, 'server_handle':int(owner), 'audio':audio, 'playlist':playlist,
                      'playback':playback, 'ffmpeg':str(Path(os.environ['RUNNER_TEMP']) / 'newsrs-pipe-ffmpeg.exe')}
            if vst is not None:
                config['effect'] = {key:value for key, value in vst.items() if key != 'latency'}
                config['effect']['parameters'] = vst.get('parameters') or []
                config['effect']['on_failure'] = 'stop'
            process.stdin.write(json.dumps(config).encode() + b'\n'); process.stdin.flush()
        finally:
            owner.Close()
        server.connect(process._handle)
        def serve():
            try:
                while True: server.respond(app, server.receive())
            except (OSError, ValueError):
                pass
        listener = threading.Thread(target=serve, daemon=True)
        listener.start()
        ready = queue.Queue(maxsize=1)
        threading.Thread(target=lambda: ready.put(process.stdout.readline(1025)), daemon=True).start()
        result = json.loads(ready.get(timeout=15))
        if result.get('status') != 'running' or type(result.get('port')) is not int:
            raise RuntimeError('Supervised bridge did not start')
        connection = http.client.HTTPConnection('127.0.0.1', result['port'], timeout=35)
        connection.request('GET', '/live/audio.ts')
        response = connection.getresponse()
        if response.status != 200: raise RuntimeError('Supervised bridge did not stream')
        data = bytearray(); deadline = time.monotonic() + 14
        while time.monotonic() < deadline:
            block = response.read1(16384)
            if not block: raise RuntimeError('Supervised bridge ended early')
            data.extend(block)
            if crash_marker is not None:
                from windows_ui_smoke import process_tree
                processes = process_tree(process.pid)
                children = processes - {process.pid}
                if len(children) != 1:
                    raise RuntimeError('Expected one running encoder child')
                marker_temp = crash_marker.with_suffix('.new')
                marker_temp.write_text(json.dumps({'bridge':process.pid, 'encoder':children.pop()}), encoding='utf-8')
                os.replace(marker_temp, crash_marker)
                while True: time.sleep(1)
        if vst is not None:
            process.stdin.write(b'{"op":"effect"}\n'); process.stdin.flush()
            reply = queue.Queue(maxsize=1)
            threading.Thread(target=lambda: reply.put(process.stdout.readline(1025)), daemon=True).start()
            state = json.loads(reply.get(timeout=15))
            if state.get('state') != 'active' or state.get('latency_frames') != vst['latency']:
                raise RuntimeError('Supervised VST3 effect is not active')
        connection.close(); connection = None
        ffmpeg = Path(config['ffmpeg'])
        decoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
            '-f', 's16le', '-ac', '2', '-ar', '48000', 'pipe:1'], input=data,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=True).stdout
        if len(decoded) < 9 * 48000 * 4: raise RuntimeError('Supervised output was too short')
        def strength(start, frequency):
            samples = struct.unpack('<96000h', decoded[start * 48000 * 4:(start + 1) * 48000 * 4])
            return math.hypot(*(sum(samples[index * 2] * fn(2 * math.pi * frequency * index / 48000)
                                  for index in range(48000)) for fn in (math.cos, math.sin)))
        if strength(2, 440) < 10 * strength(2, 880) or strength(8, 880) < 10 * strength(8, 440):
            raise RuntimeError('Supervised output did not contain the two tracks in order')
        process.stdin.write(b'stop\n'); process.stdin.flush()
        if process.wait(timeout=20) != 0: raise RuntimeError('Supervised bridge failed to stop')
        print(json.dumps({'cooperative_job_bridge_two_tracks':True,
                          'supervised_bridge_vst3_active':vst is not None}), flush=True)
    finally:
        if connection is not None: connection.close()
        if job is not None: job.close()
        if process is not None and process.poll() is None: process.wait(timeout=10)
        server.close()
        if listener is not None: listener.join(timeout=5)


def verify_full_supervisor(data_dir, vst, *, failure_policy=None, verify_gain=False):
    """Exercise the real Windows supervisor with an explicitly trusted fixture."""
    import queue
    effect = {key:value for key, value in vst.items() if key not in ('latency', 'kind')}
    effect['parameters'] = vst.get('parameters') or []
    effect['on_failure'] = failure_policy or 'stop'
    ffmpeg = Path(os.environ['RUNNER_TEMP']) / 'newsrs-pipe-ffmpeg.exe'
    bootstrap = ("import json,site,sys; site.addsitedir(sys.argv.pop(1)); sys.path.insert(0,sys.argv.pop(1)); "
                 "from newsrs.windows_hls_supervisor import run; "
                 "effect=json.loads(sys.stdin.buffer.readline()); sys.exit(run(sys.argv[1],internal_effect=effect))")
    environment = {key:value for key, value in os.environ.items() if not key.startswith('NEWSRS_AGENT_')}
    environment['NEWSRS_DATA_DIR'] = str(data_dir)
    environment['NEWSRS_INTERNAL_PYTHON_SITE'] = sysconfig.get_path('purelib')
    process = subprocess.Popen([sys._base_executable, '-I', '-c', bootstrap, sysconfig.get_path('purelib'),
        str(Path(__file__).resolve().parents[2]/'backend'), str(ffmpeg)], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment)
    connection = None
    def read_reply(timeout=20):
        result = queue.Queue(maxsize=1)
        threading.Thread(target=lambda: result.put(process.stdout.readline(1025)), daemon=True).start()
        return json.loads(result.get(timeout=timeout))
    try:
        process.stdin.write(json.dumps(effect).encode('utf-8')+b'\n'); process.stdin.flush()
        ready = read_reply()
        if ready.get('status') != 'running': raise RuntimeError('Full supervisor did not start')
        connection = http.client.HTTPConnection('127.0.0.1', ready['port'], timeout=35)
        connection.request('GET', '/live/audio.ts'); response = connection.getresponse()
        if response.status != 200: raise RuntimeError('Full supervisor did not stream')
        captured = bytearray(); started = time.monotonic(); deadline = started + 14
        switch_stage = 0
        def control(message):
            process.stdin.write(json.dumps(message, separators=(',', ':')).encode('ascii') + b'\n')
            process.stdin.flush()
            return read_reply()
        while time.monotonic() < deadline:
            block = response.read1(16384)
            if not block:
                if failure_policy == 'stop': break
                raise RuntimeError('Full supervisor audio ended early')
            captured.extend(block)
            if failure_policy is None and switch_stage < 4:
                status = control({'op':'effect-control'})
                if status.get('state') == 'active':
                    session = status['session_id']
                    if switch_stage == 0 and time.monotonic() - started >= 2:
                        if control({'op':'effect-bypass', 'session_id':'f'*32, 'bypassed':True}) != {'state':'changed'}:
                            raise RuntimeError('Stale effect session was accepted')
                        if control({'op':'effect-bypass', 'session_id':session, 'bypassed':True}) != {'state':'accepted'}:
                            raise RuntimeError('Effect bypass was not accepted')
                        switch_stage = 1
                    elif switch_stage == 1 and status['bypassed'] and not status['pending']:
                        switch_stage = 2
                    elif switch_stage == 2 and time.monotonic() - started >= 7:
                        if control({'op':'effect-bypass', 'session_id':session, 'bypassed':False}) != {'state':'accepted'}:
                            raise RuntimeError('Effect reactivation was not accepted')
                        switch_stage = 3
                    elif switch_stage == 3 and not status['bypassed'] and not status['pending']:
                        switch_stage = 4
        if failure_policy == 'stop' and block:
            raise RuntimeError('Failed effect did not stop supervised audio')
        process.stdin.write(b'{"op":"effect"}\n'); process.stdin.flush()
        state = read_reply()
        expected_state = {'stop':'failed', 'dry':'fallback'}.get(failure_policy, 'active')
        if state.get('state') != expected_state or state.get('latency_frames') != vst['latency']:
            raise RuntimeError('Full supervisor did not report the expected effect state')
        if failure_policy is None and switch_stage != 4:
            raise RuntimeError('Full supervisor did not complete both effect switches')
        connection.close(); connection = None
        if failure_policy == 'stop':
            process.stdin.write(b'stop\n'); process.stdin.flush()
            if process.wait(timeout=20) != 0: raise RuntimeError('Full supervisor did not stop cleanly')
            print(json.dumps({'full_supervisor_failure':vst['kind'], 'policy':'stop', 'effect_state':'failed'}), flush=True)
            return
        decoded = subprocess.run([str(ffmpeg), '-v','error','-f','mpegts','-i','pipe:0',
            '-f','s16le','-ac','2','-ar','48000','pipe:1'], input=captured,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=True).stdout
        if len(decoded) < 9*48000*4: raise RuntimeError('Full supervisor audio too short')
        def strength(start, frequency, channel):
            samples = struct.unpack('<96000h', decoded[start*48000*4:(start+1)*48000*4])
            return math.hypot(*(sum(samples[index*2+channel]*fn(2*math.pi*frequency*index/48000)
                                   for index in range(48000)) for fn in (math.cos, math.sin)))
        for start, expected, other, channel in ((2,440,880,0),(2,660,990,1),(8,880,440,0),(8,990,660,1)):
            if strength(start,expected,channel) < 10*strength(start,other,channel):
                raise RuntimeError('Full supervisor stereo did not contain both tracks in order')
        if verify_gain:
            levels = [[strength(start, frequency, channel) for start, frequency in ((1, first), (4, first), (9, second))]
                      for channel, first, second in ((0,440,880), (1,660,990))]
            ratios = [[round(wet1/dry, 3), round(wet2/dry, 3)] for wet1, dry, wet2 in levels]
            print(json.dumps({'gain_probe_wet_dry_wet_ratios':ratios}), flush=True)
            if not all(.12 < first < .5 and .12 < second < .5 for first, second in ratios):
                raise RuntimeError('Audio did not show the expected wet-dry-wet gain changes')
        process.stdin.write(b'stop\n'); process.stdin.flush()
        if process.wait(timeout=20) != 0: raise RuntimeError('Full supervisor did not stop cleanly')
        if failure_policy == 'dry':
            print(json.dumps({'full_supervisor_failure':vst['kind'], 'policy':'dry',
                              'effect_state':'fallback', 'two_stereo_tracks':True}), flush=True)
        else:
            print(json.dumps({'full_windows_supervisor_vst3_active':True, 'two_stereo_tracks':True,
                              'bypass_and_restore_confirmed':True, 'stale_effect_session_rejected':True}), flush=True)
    finally:
        if connection is not None: connection.close()
        if process.poll() is None:
            process.kill(); process.wait(timeout=15)


def main(crash_marker=None, vst_paths=None, fault_paths=None, verify_gain=False):
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / 'backend'))
    from newsrs.migrate import upgrade_database
    with tempfile.TemporaryDirectory(prefix='nrs-pipe-', dir=os.environ['RUNNER_TEMP']) as directory:
        data = Path(directory) / 'data'
        from newsrs.windows_files import create_private_directory, hold_directory
        with hold_directory(data.parent): create_private_directory(data)
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        for key in tuple(os.environ):
            if key.startswith('NEWSRS_AGENT_'):
                os.environ.pop(key)
        playlist, audio, playback = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        os.environ['NEWSRS_AGENT_PLAYLIST_TOKEN'] = playlist
        os.environ['NEWSRS_AGENT_AUDIO_TOKEN'] = audio
        os.environ['NEWSRS_AGENT_PLAYBACK_TOKEN'] = playback
        upgrade_database(data / 'newsrs.sqlite3')
        from synthetic_restore_fixture import populate
        from fastapi.testclient import TestClient
        from newsrs.db import create_sqlite_engine
        from newsrs.job_queue import JobQueue
        from newsrs.main import app as ordinary_app
        fixture = populate(data)
        engine = create_sqlite_engine(data / 'newsrs.sqlite3')
        try:
            queue = JobQueue(engine)
            lease = queue.claim()
            if lease is None or lease.job.id != fixture['queued_id']:
                raise RuntimeError('Second synthetic track job was not available')
            second_audio = data / 'music-artifacts' / f'{lease.job.id}.wav'
            with wave.open(str(second_audio), 'wb') as output:
                output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000)
                output.writeframes(b''.join(struct.pack('<hh', *(int(6000 * math.sin(2 * math.pi * frequency * i / 48000))
                    for frequency in (880, 990))) for i in range(6 * 48000)))
            contents = second_audio.read_bytes()
            queue.finish_artifact(lease.job.id, lease.token, hashlib.sha256(contents).hexdigest(),
                {'bytes':len(contents), 'frames':6 * 48000, 'sample_rate':48000, 'channels':2, 'sample_width':2})
        finally:
            engine.dispose()
        with TestClient(ordinary_app) as ordinary:
            decision = ordinary.post(f"/api/v1/tracks/{fixture['audio_id']}/decisions",
                                     json={'decision': 'approved', 'expected_sequence': 0})
            if decision.status_code != 201:
                raise RuntimeError('Fixture approval failed')
            added = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': fixture['audio_id'], 'expected_revision': 0})
            if added.status_code != 201:
                raise RuntimeError('Fixture playlist addition failed')
            entry = added.json()['entries'][0]['id']
            decision = ordinary.post(f"/api/v1/tracks/{fixture['queued_id']}/decisions",
                                     json={'decision': 'approved', 'expected_sequence': 0})
            if decision.status_code != 201: raise RuntimeError('Second fixture approval failed')
            added = ordinary.post('/api/v1/playlist/entries', json={'artifact_id':fixture['queued_id'], 'expected_revision':1})
            if added.status_code != 201: raise RuntimeError('Second fixture playlist addition failed')
            entry2 = added.json()['entries'][1]['id']
        from newsrs.agent_audio_api import app
        server = WindowsAudioPipeServer()
        job = None
        process = None
        try:
            job = WindowsProcessJob()
            bootstrap = ("import runpy,site,sys; site.addsitedir(sys.argv.pop(1)); "
                         "sys.argv[0]=sys.argv.pop(1); sys.path.insert(0,sys.argv.pop(1)); "
                         "runpy.run_path(sys.argv[0],run_name='__main__')")
            child_env = {key: value for key, value in os.environ.items()
                         if not key.startswith('NEWSRS_AGENT_') and key != 'NEWSRS_DATA_DIR'}
            server_handle = win32api.OpenProcess(0x1000 | 0x100000, True, os.getpid())
            try:
                startup = subprocess.STARTUPINFO()
                startup.lpAttributeList = {'handle_list': [int(server_handle)]}
                process = job.start_cooperative([sys._base_executable, '-I', '-c', bootstrap,
                    sysconfig.get_path('purelib'), __file__, str(Path(__file__).resolve().parent), '--client'],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=child_env,
                    close_fds=True, startupinfo=startup)
                inherited_server_handle = int(server_handle)
            finally:
                server_handle.Close()
            vst = None
            if vst_paths is not None:
                host, plugin, bundle = vst_paths
                sys.path.insert(0, str(root / 'tools/probes/windows_vst3'))
                from check import classes, invoke
                listing = invoke(host, bundle or plugin, '--list')
                if listing.returncode: raise RuntimeError('Cannot inspect synthetic VST fixture')
                if bundle:
                    if (listing.stdout[:12] != b'NRSV3L\x01\x00\x01\x00\x00\x00'
                            or listing.stdout[12:44] != b'445046206173636C5145334400000000'):
                        raise RuntimeError('Unexpected pinned effect class')
                    class_id = listing.stdout[12:44].decode('ascii')
                else:
                    class_id = classes(listing.stdout)['Synthetic fixed delay']
                vst = {'host':str(host), 'plugin':str(plugin), 'host_size':host.stat().st_size,
                       'plugin_size':plugin.stat().st_size, 'host_sha256':hashlib.sha256(host.read_bytes()).hexdigest(),
                       'plugin_sha256':hashlib.sha256(plugin.read_bytes()).hexdigest(),
                       'class_id':class_id, 'bundle':str(bundle) if bundle else None,
                       'parameters':[{'id':3,'value':0.0}] if bundle else None, 'latency':0 if bundle else 513}
            faults = []
            for path in fault_paths or ():
                faults.append({**vst, 'plugin': str(path), 'plugin_size': path.stat().st_size,
                               'plugin_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                               'kind': 'stall' if 'stall' in path.name else 'crash'})
            process.stdin.write(json.dumps({'name': server.name, 'server_handle': inherited_server_handle, 'playlist': playlist, 'audio': audio, 'playback': playback, 'entry': entry, 'entry2': entry2, 'vst':vst, 'faults':faults,
                'sha256': hashlib.sha256(fixture['audio']).hexdigest(), 'size': len(fixture['audio']),
                'range_sha256': hashlib.sha256(fixture['audio'][:32]).hexdigest()}).encode('utf-8') + b'\n')
            process.stdin.close(); process.stdin = None
            server.connect(process._handle)
            win32file.WriteFile(server.pipe, b'R')
            while True:
                request = server.receive()
                if request == {'probe': 'live_done'}:
                    break
                server.respond(app, request)
            request = server.receive()
            try:
                server.respond(app, request)
            except Exception as error:
                pending = [error]
                errors = []
                seen = set()
                while pending:
                    current = pending.pop()
                    if id(current) in seen:
                        continue
                    seen.add(id(current))
                    errors.append(getattr(current, 'winerror', None))
                    pending.extend(getattr(current, 'exceptions', ()))
                    if current.__cause__ is not None:
                        pending.append(current.__cause__)
                    if current.__context__ is not None and current.__context__ is not current.__cause__:
                        pending.append(current.__context__)
                if not any(code in (109, 232, 233) for code in errors):
                    raise
            else:
                raise RuntimeError('Client disconnect was not detected')
            stdout, stderr = process.communicate(timeout=15)
            if process.returncode:
                raise RuntimeError('Client failed: ' + stderr[-1000:].decode('utf-8', 'replace'))
            responses = json.loads(stdout)
            statuses = [item['status'] for item in responses]
            if (statuses != [401, 403, 200, 403, 401, 403, 200, 206]
                    or len(responses[2]['body']['entries']) != 2 or responses[6]['chunks'] < 2
                    or responses[0].get('two_verified_tracks_encoded_in_order') is not True
                    or responses[0].get('live_player_two_tracks') is not True
                    or (vst is not None and responses[0].get('live_player_vst3_active') is not True)
                    or (faults and responses[0].get('live_faults_stopped') != ['crash', 'stall'])
                    or (faults and responses[0].get('live_faults_dry_stereo') != ['crash', 'stall'])
                    or (vst is not None and vst['bundle'] and not responses[0].get('real_vst_level_ratios'))):
                raise RuntimeError('Unexpected scoped results: ' + json.dumps(statuses))
            print(json.dumps({'separate_client': True, 'asgi_in_server': True,
                              'statuses': statuses, 'playlist_entries': 2, 'two_verified_tracks_encoded_in_order': True, 'live_player_two_tracks': True,
                              'audio_bytes': responses[6]['size'], 'audio_sha256_matches': True,
                              'audio_chunks': responses[6]['chunks'],
                              'client_disconnect_detected': True, 'playlist_rules_and_playback_lease': True,
                              'range_bytes': responses[7]['size'], 'range_sha256_matches': True,
                              'live_player_vst3_active':vst is not None,
                              'live_faults_stopped':responses[0].get('live_faults_stopped'),
                              'live_faults_dry_stereo':responses[0].get('live_faults_dry_stereo'),
                              'real_vst_level_ratios':responses[0].get('real_vst_level_ratios')}), flush=True)
        finally:
            server.close()
            if process is not None and process.poll() is None:
                process.kill(); process.wait(timeout=10)
            if job is not None: job.close()
        verify_supervised_bridge(app, audio, playlist, playback, crash_marker, vst)
        if vst is not None and crash_marker is None:
            verify_full_supervisor(data, vst, verify_gain=verify_gain)
            for fault in faults:
                for policy in ('stop', 'dry'):
                    verify_full_supervisor(data, fault, failure_policy=policy)


if __name__ == '__main__':
    if sys.argv[1:] == ['--client']:
        client()
    elif len(sys.argv) == 3 and sys.argv[1] == '--crash-owner':
        marker = Path(sys.argv[2]).resolve(strict=False)
        runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
        if not marker.parent.is_relative_to(runner) or marker.name != 'bridge-crash-ready.json':
            raise SystemExit('Invalid disposable crash marker')
        main(marker)
    elif len(sys.argv) == 6 and sys.argv[1] == '--vst-test':
        runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
        host, plugin, crash, stall = (Path(value).resolve(strict=True) for value in sys.argv[2:])
        if (not host.is_relative_to(runner) or not plugin.is_relative_to(runner)
                or not crash.is_relative_to(runner) or not stall.is_relative_to(runner)
                or host.name != 'newsrs_vst3_host.exe' or plugin.name != 'newsrs_vst3_realtime_fixture.dll'
                or crash.name != 'newsrs_vst3_crash_fixture.dll' or stall.name != 'newsrs_vst3_stall_fixture.dll'):
            raise SystemExit('Only freshly built synthetic VST3 files are allowed')
        main(vst_paths=(host, plugin, None), fault_paths=(crash, stall))
    elif len(sys.argv) == 4 and sys.argv[1] == '--gain-vst-test':
        runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
        host, plugin = (Path(value).resolve(strict=True) for value in sys.argv[2:])
        if (not host.is_relative_to(runner) or not plugin.is_relative_to(runner)
                or host.name != 'newsrs_vst3_host.exe' or plugin.name != 'newsrs_vst3_gain_fixture.dll'):
            raise SystemExit('Only freshly built synthetic gain fixture is allowed')
        main(vst_paths=(host, plugin, None), verify_gain=True)
    elif len(sys.argv) == 4 and sys.argv[1] == '--real-vst-test':
        runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
        host, bundle = (Path(value).resolve(strict=True) for value in sys.argv[2:])
        plugin = bundle / 'Contents' / 'x86_64-win' / '3BandEQ.vst3'
        if (not host.is_relative_to(runner) or not bundle.is_relative_to(runner) or host.name != 'newsrs_vst3_host.exe'
                or bundle.name != '3BandEQ.vst3' or not plugin.is_file()
                or hashlib.sha256(plugin.read_bytes()).hexdigest() != '6ee75ed5a854d4e939c3ca1abfcf15ae58889a1682cc1620851ea7c4754f7bbf'):
            raise SystemExit('Only freshly built host and pinned test VST3 are allowed')
        main(vst_paths=(host, plugin, bundle))
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit('Unexpected argument')
