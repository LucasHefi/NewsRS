#!/usr/bin/env python3
"""Narrow test-only relay from one loopback HLS bridge to isolated OBS."""
import argparse
from array import array
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import wave

from flatpak_obs_hls_smoke import OBS_CHILD, OBS_EXPERIMENT, generated_audio_experiment

SEGMENT = re.compile(r'/hls/[0-9]+/0/[0-9a-f-]{36}\.ts\Z', re.ASCII)
MAX_BYTES = 16 * 1024 * 1024


def valid_segment(path):
    return isinstance(path, str) and SEGMENT.fullmatch(path) is not None


class ThreadedUnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def local_stream_experiment(experiment):
    """Record the same test input at a receiver confined to OBS's private network."""
    allow = "'SetRecordDirectory','GetRecordDirectory','StartRecord','StopRecord'"
    setup_anchor = "  source=await call('CreateInput',{'sceneName':scene,'inputName':'Synthetic HLS'"
    start_anchor = "   await call('StartRecord');await asyncio.sleep(1)"
    stop_anchor = "  if not recorded or (await call('GetStreamStatus'))['outputActive']:raise RuntimeError('unexpected recording or stream state')"
    path_anchor = "  if path.parent!=output.resolve() or not path.is_file() or path.stat().st_size>100*1024*1024:raise RuntimeError('unsafe recording')"
    result_anchor = "'recording_stopped':True,"
    for anchor in (allow, setup_anchor, start_anchor, stop_anchor, path_anchor, result_anchor):
        if anchor not in experiment: raise RuntimeError('OBS stream fixture changed')
    setup = '''  import socket, atexit
  with socket.socket() as reservation:
   reservation.bind(('127.0.0.1',0));receiver_port=reservation.getsockname()[1]
  capture=output/'synthetic-stream.mkv'
  receiver=subprocess.Popen(['/usr/bin/ffmpeg','-nostdin','-v','error','-listen','1','-i',f'rtmp://127.0.0.1:{receiver_port}/live/newsrs-test',
   '-map','0:v:0','-map','0:a:0','-c','copy','-f','matroska',str(capture)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,close_fds=True)
  def cleanup_receiver():
   if receiver.poll() is None:
    receiver.terminate()
    try:receiver.wait(timeout=5)
    except subprocess.TimeoutExpired:receiver.kill();receiver.wait(timeout=5)
  atexit.register(cleanup_receiver)
  for _ in range(100):
   if receiver.poll() is not None:raise RuntimeError('Local receiver exited')
   if any(line.split()[1].endswith(':'+format(receiver_port,'04X')) and line.split()[3]=='0A' for line in Path('/proc/net/tcp').read_text().splitlines()[1:]):break
   await asyncio.sleep(.05)
  else:raise RuntimeError('Local receiver unavailable')
  await call('SetProfileParameter',{'parameterCategory':'SimpleOutput','parameterName':'StreamEncoder','parameterValue':'x264'})
  await call('SetProfileParameter',{'parameterCategory':'SimpleOutput','parameterName':'VBitrate','parameterValue':'400'})
  endpoint=f'rtmp://127.0.0.1:{receiver_port}/live'
  await call('SetStreamServiceSettings',{'streamServiceType':'rtmp_custom','streamServiceSettings':{'server':endpoint,'key':'newsrs-test'}})
  service=await call('GetStreamServiceSettings');settings=_dictionary(service.get('streamServiceSettings'))
  if service.get('streamServiceType')!='rtmp_custom' or settings.get('server')!=endpoint or settings.get('key')!='newsrs-test':raise RuntimeError('Invalid local destination')
  await call('CreateInput',{'sceneName':scene,'inputName':'Synthetic background','inputKind':'color_source_v3',
   'inputSettings':{'width':640,'height':360,'color':0xff2020f0},'sceneItemEnabled':True})
'''
    stop = '''  if (await call('GetStreamStatus'))['outputActive']:
   await call('StopStream')
  for _ in range(100):
   if not (await call('GetStreamStatus'))['outputActive']:break
   await asyncio.sleep(.1)
  else:raise RuntimeError('Local stream did not stop')
  try:_,receiver_errors=receiver.communicate(timeout=15)
  except subprocess.TimeoutExpired:raise RuntimeError('Local receiver did not finish')
  if receiver.returncode!=0:raise RuntimeError('Local receiver failed: '+receiver_errors.decode(errors='replace')[-300:])
'''
    video = '''  path=capture.resolve(strict=True)
  if path.parent!=output.resolve() or not path.is_file() or path.stat().st_size>100*1024*1024:raise RuntimeError('Invalid local stream capture')
  frame=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-ss','2','-i',str(path),'-map','0:v:0','-frames:v','1',
   '-vf','scale=64:36','-f','rawvideo','-pix_fmt','rgba','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout
  if len(frame)!=64*36*4:raise RuntimeError('Local stream image missing')
  red=sum(1 for i in range(0,len(frame),4) if frame[i]>180 and frame[i+1]<90 and frame[i+2]<90 and frame[i+3]>200)
  if red<1900:raise RuntimeError('Local stream image did not match')
'''
    experiment = experiment.replace(allow, allow + ",'SetStreamServiceSettings','GetStreamServiceSettings','StartStream','StopStream'", 1)
    experiment = experiment.replace(setup_anchor, setup + setup_anchor, 1)
    experiment = experiment.replace(start_anchor, "   await call('StartStream');await call('StartRecord');await asyncio.sleep(1)\n   if not (await call('GetStreamStatus'))['outputActive']:raise RuntimeError('Local stream did not start')", 1)
    experiment = experiment.replace(stop_anchor, stop + stop_anchor, 1)
    experiment = experiment.replace(path_anchor, path_anchor + '\n' + video, 1)
    return experiment.replace(result_anchor, "'local_rtmp_received':True,'received_red_pixels':red,'receiver_exit':receiver.returncode," + result_anchor, 1)


def run_obs(port, segment, artifact, *, local_stream=False):
    """Expose only a manifest and its one segment to a disposable OBS process."""
    if type(port) is not int or not 1 <= port <= 65535 or not valid_segment(segment):
        raise ValueError('Invalid bridge address or segment')
    if artifact.is_symlink() or not artifact.is_file():
        raise ValueError('Invalid disposable audio')
    if artifact.stat().st_size > 32 * 1024 * 1024: raise ValueError('Oversized disposable audio')
    with wave.open(str(artifact), 'rb') as source:
        frames = source.getnframes()
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (2, 2, 48000) or not 474000 <= frames <= 2880000:
            raise ValueError('Unexpected generated audio format')
        raw = source.readframes(frames)
    if len(raw) != frames * 4: raise ValueError('Incomplete generated audio')
    samples = array('h'); samples.frombytes(raw)
    if sys.byteorder != 'little': samples.byteswap()
    reduced = array('h', (sum(samples[index:index + 12]) // 12 for index in range(0, len(samples) - 11, 12)))
    if sys.byteorder != 'little': reduced.byteswap()
    reference = reduced.tobytes()
    if not 158000 <= len(reference) <= 960000:
        raise ValueError('Unexpected generated audio duration')
    # The existing comparison requires ten seconds; permit a few missing
    # boundary samples without modifying the original audio or its digest.
    reference += b'\0' * max(0, 160000 - len(reference))
    experiment = generated_audio_experiment(OBS_EXPERIMENT, reference)
    if local_stream: experiment = local_stream_experiment(experiment)
    counts = {'manifest': 0, 'segment': 0}
    with tempfile.TemporaryDirectory(prefix='newsrs-obs-relay-') as temp:
        root = Path(temp); root.chmod(0o700)
        path = root / 'audio.sock'
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(75)
                if hasattr(socket, 'SO_PEERCRED'):
                    _, uid, _ = struct.unpack('3i', self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if uid != os.getuid(): return
                command = self.rfile.readline(3)
                if command not in (b'M\n', b'S\n'): return
                kind = 'manifest' if command == b'M\n' else 'segment'
                target = '/hls/index.m3u8' if kind == 'manifest' else segment
                try:
                    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
                    try:
                        connection.request('GET', target, headers={'Accept-Encoding': 'identity', 'Connection': 'close'})
                        response = connection.getresponse()
                        content = response.read(MAX_BYTES + 1)
                        if len(content) > MAX_BYTES: raise ValueError('oversized')
                        status = response.status
                    finally:
                        connection.close()
                    counts[kind] += 1
                    self.wfile.write(f'{status} {len(content)}\n'.encode('ascii') + content)
                except (OSError, ValueError, http.client.HTTPException):
                    self.wfile.write(b'502 0\n')
        with ThreadedUnixServer(str(path), Handler) as server:
            os.chmod(path, 0o600)
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                command = ['unshare', '--user', '--map-root-user', '--net', sys.executable, str(Path(__file__).resolve()),
                           '--inner', str(path), '--segment', segment, '--parent-net', str(os.stat('/proc/self/ns/net').st_ino),
                           '--guard-port', str(port)]
                child = subprocess.run(command, input=experiment, text=True, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, timeout=150)
            finally:
                server.shutdown(); thread.join(timeout=5)
            if child.returncode:
                raise RuntimeError('Isolated OBS test failed: ' + child.stderr[-1500:])
            result = json.loads(child.stdout)
            obs = result.get('obs', {}); trial = obs.get('obs_smoke', {}).get('integration', {})
            if (not result.get('private_network') or not obs.get('pass') or not obs.get('private_network_verified')
                    or not obs.get('host_test_listener_reachable') or not trial.get('audio_test_ok')
                    or not trial.get('recording_inactive_confirmed') or not trial.get('stream_inactive')
                    or not trial.get('generated_audio_similarity', {}).get('matched')
                    or (local_stream and (trial.get('local_rtmp_received') is not True or trial.get('received_red_pixels', 0) < 1900 or trial.get('receiver_exit') != 0))
                    or not counts['manifest'] or not counts['segment']):
                raise RuntimeError('Isolated OBS evidence incomplete')
            return {'private_network': True, 'narrow_unix_relay': True, 'manifest_requests': counts['manifest'],
                    'segment_requests': counts['segment'], 'obs': obs}


def inner(path, segment, parent_net, guard_port):
    if not valid_segment(segment) or not Path(path).is_socket(): raise ValueError('Invalid test relay')
    if not parent_net or os.stat('/proc/self/ns/net').st_ino == parent_net or not 1 <= guard_port <= 65535:
        raise RuntimeError('Private network required')
    subprocess.run(['/usr/sbin/ip', 'link', 'set', 'lo', 'up'], check=True, timeout=5)
    net = subprocess.run(['/usr/sbin/ip', '-json', 'link', 'show'], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, check=True, timeout=5)
    interfaces = {entry['ifname'] for entry in json.loads(net.stdout)}
    if interfaces != {'lo'}: raise RuntimeError('Private network required')
    with socket.socket() as guard:
        guard.settimeout(.5)
        if guard.connect_ex(('127.0.0.1', guard_port)) == 0: raise RuntimeError('Host bridge unexpectedly reachable')
    experiment = sys.stdin.read(200000)
    if not experiment.startswith('\nimport asyncio, json, math, os, struct, subprocess, sys, time\n'):
        raise ValueError('Invalid test experiment')
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args): pass
        def do_GET(self):
            if self.path not in ('/hls/index.m3u8', segment):
                self.send_error(404); return
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(75); client.connect(path)
                    client.sendall(b'M\n' if self.path == '/hls/index.m3u8' else b'S\n')
                    with client.makefile('rb') as stream:
                        header = stream.readline(64).decode('ascii').strip().split()
                        if len(header) != 2: raise ValueError('invalid response')
                        status, length = map(int, header)
                        if not 100 <= status <= 599 or not 0 <= length <= MAX_BYTES: raise ValueError('invalid length')
                        data = stream.read(length)
                        if len(data) != length: raise ValueError('short response')
                self.send_response(status)
                self.send_header('Content-Type', 'application/vnd.apple.mpegurl' if self.path.endswith('.m3u8') else 'video/mp2t')
                self.send_header('Content-Length', str(length)); self.send_header('Cache-Control', 'no-store')
                self.end_headers(); self.wfile.write(data)
            except (OSError, ValueError): self.send_error(502)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        inode = str(os.stat('/proc/self/ns/net').st_ino)
        child = subprocess.run([sys.executable, '-c', OBS_CHILD, str(Path(__file__).resolve().parent),
                                str(server.server_port), inode, '0', experiment],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, timeout=130)
        if child.returncode: raise RuntimeError('OBS isolation probe failed: ' + child.stderr[-1500:])
        print(json.dumps({'private_network': True, 'obs': json.loads(child.stdout)}))
    finally:
        server.shutdown(); thread.join(timeout=5); server.server_close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--inner', required=True)
    parser.add_argument('--segment', required=True)
    parser.add_argument('--parent-net', required=True, type=int)
    parser.add_argument('--guard-port', required=True, type=int)
    args = parser.parse_args()
    inner(args.inner, args.segment, args.parent_net, args.guard_port)
