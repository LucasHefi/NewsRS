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
import select
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave

import httpx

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


def app_control_experiment(experiment):
    """Replace direct stream commands with a test-only control rendezvous."""
    setup = "  source=await call('CreateInput',{'sceneName':scene,'inputName':'Synthetic HLS'"
    start = "   await call('StartStream');await call('StartRecord');await asyncio.sleep(1)"
    stop = "  if (await call('GetStreamStatus'))['outputActive']:\n   await call('StopStream')"
    if any(part not in experiment for part in (setup, start, stop)):
        raise RuntimeError('OBS control fixture changed')
    relay = '''  async def copy_stream(reader,writer):
   try:
    while data:=await reader.read(65536):writer.write(data);await writer.drain()
   finally:writer.close()
  async def obs_relay(reader,writer):
   try:
    upstream,downstream=await asyncio.open_connection('127.0.0.1',config['port'])
    await asyncio.gather(copy_stream(reader,downstream),copy_stream(upstream,writer))
   except (OSError,ConnectionError):writer.close()
  relay=await asyncio.start_unix_server(obs_relay,path='/work/control/obs.sock')
  os.chmod('/work/control/obs.sock',0o600)
  fd=os.open('/work/control/ready.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'w') as marker:json.dump({'password':config['password']},marker)
  async def wait_marker(name):
   for _ in range(600):
    if Path('/work/control/'+name).is_file():return
    await asyncio.sleep(.1)
   raise RuntimeError('Control coordination timed out')
'''
    experiment = experiment.replace(setup, relay + setup, 1)
    experiment = experiment.replace(start, "   await wait_marker('start.done');await call('StartRecord');await asyncio.sleep(1)", 1)
    experiment = experiment.replace(stop, "  Path('/work/control/ready-stop').touch()\n  await wait_marker('stop.done')\n  relay.close();await relay.wait_closed()", 1)
    experiment = experiment.replace("'local_rtmp_received':True", "'newsrs_controlled':True,'local_rtmp_received':True", 1)
    return experiment


def controlled_child(command, experiment, root, origin, browser_path=None):
    """Forward one test OBS socket and control it through the running Flatpak."""
    if not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}', origin): raise ValueError('Invalid test application origin')
    class Forward(socketserver.BaseRequestHandler):
        def handle(self):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as upstream:
                upstream.settimeout(5); upstream.connect(str(root / 'obs.sock'))
                self.request.settimeout(5)
                peers = (self.request, upstream)
                while True:
                    ready, _, _ = select.select(peers, [], [], 20)
                    if not ready: return
                    for source in ready:
                        data = source.recv(65536)
                        if not data: return
                        (upstream if source is self.request else self.request).sendall(data)
    class Forwarder(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = False
    with tempfile.TemporaryFile(mode='w+t') as out, tempfile.TemporaryFile(mode='w+t') as err:
        child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=out, stderr=err, text=True, start_new_session=True)
        try:
            child.stdin.write(experiment); child.stdin.close()
            def wait_file(name, timeout=90):
                deadline = time.monotonic()+timeout
                while time.monotonic()<deadline:
                    if (root/name).is_file(): return
                    if child.poll() is not None:
                        err.seek(0)
                        raise RuntimeError('Isolated OBS stopped before control: ' + err.read()[-1800:])
                    time.sleep(.05)
                raise RuntimeError('Isolated OBS control timed out')
            wait_file('ready.json')
            data=json.loads((root/'ready.json').read_text())
            if set(data)!={'password'} or not isinstance(data['password'],str) or not data['password']:
                raise RuntimeError('Invalid test OBS credentials')
            with Forwarder(('127.0.0.1',0),Forward) as forwarder:
                thread=threading.Thread(target=forwarder.serve_forever,daemon=True);thread.start()
                try:
                    credentials={'port':forwarder.server_address[1], 'password':data['password']}
                    if browser_path:
                        if not Path(browser_path).is_absolute() or not Path(browser_path).is_file():
                            raise ValueError('Invalid test browser')
                        with tempfile.TemporaryFile(mode='w+t') as browser_errors:
                            browser=subprocess.Popen(['node',str(Path(__file__).with_name('flatpak_obs_stream_control_browser.cjs'))],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=browser_errors,text=True,bufsize=1,start_new_session=True)
                            try:
                                browser.stdin.write(json.dumps({'origin':origin,**credentials,'chromium':str(browser_path)})+'\n');browser.stdin.flush()
                                def phase(expected):
                                    if not select.select([browser.stdout],[],[],60)[0] or browser.stdout.readline().strip()!=expected:
                                        browser_errors.seek(0);raise RuntimeError('Browser control failed: '+browser_errors.read()[-500:])
                                phase('started');(root/'start.done').touch()
                                wait_file('ready-stop');browser.stdin.write('stop\n');browser.stdin.flush()
                                phase('stopped');(root/'stop.done').touch()
                                if browser.wait(timeout=20)!=0:raise RuntimeError('Browser control did not exit cleanly')
                            finally:
                                if browser.poll() is None:
                                    try:os.killpg(browser.pid,signal.SIGTERM)
                                    except ProcessLookupError:pass
                                    try:browser.wait(timeout=10)
                                    except subprocess.TimeoutExpired:
                                        try:os.killpg(browser.pid,signal.SIGKILL)
                                        except ProcessLookupError:pass
                                        browser.wait(timeout=5)
                    else:
                        with httpx.Client(base_url=origin,headers={'Origin':origin},timeout=30,trust_env=False) as client:
                            def control(action):
                                preview=client.post('/api/v1/obs/stream-control/preview',json={**credentials,'action':action})
                                if preview.status_code!=200 or not preview.json().get('ticket'):
                                    raise RuntimeError('NewsRS stream preview failed: '+str(preview.status_code))
                                if action=='start' and preview.json().get('destination_checked') is not True:
                                    raise RuntimeError('NewsRS did not check the destination')
                                response=client.post('/api/v1/obs/stream-control/execute',json={**credentials,'action':action,
                                    'ticket':preview.json()['ticket'],'confirmed':True})
                                if response.status_code!=200 or response.json().get('outcome')!='observed' or response.json().get('status',{}).get('active')!=(action=='start'):
                                    raise RuntimeError('NewsRS stream action was not observed: '+str(response.status_code))
                            control('start'); (root/'start.done').touch()
                            wait_file('ready-stop'); control('stop'); (root/'stop.done').touch()
                    child.wait(timeout=90)
                finally:
                    forwarder.shutdown(); thread.join(timeout=5)
            out.seek(0);err.seek(0)
            return subprocess.CompletedProcess(command,child.returncode,out.read(),err.read())
        finally:
            if child.poll() is None:
                try: os.killpg(child.pid, signal.SIGTERM)
                except ProcessLookupError: pass
                try: child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    try: os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                    child.wait(timeout=5)


def run_obs(port, segment, artifact, *, local_stream=False, control_origin=None, browser_path=None):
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
    if control_origin:
        if not local_stream or not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}', control_origin):
            raise ValueError('Invalid application control configuration')
        experiment = app_control_experiment(experiment)
    elif browser_path:
        raise ValueError('Browser control requires a test application')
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
                if control_origin:
                    command.extend(['--control-dir',str(root)])
                    child=controlled_child(command,experiment,root,control_origin,browser_path)
                else:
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
                    or (control_origin and trial.get('newsrs_controlled') is not True)
                    or not counts['manifest'] or not counts['segment']):
                raise RuntimeError('Isolated OBS evidence incomplete')
            return {'private_network': True, 'narrow_unix_relay': True, 'manifest_requests': counts['manifest'],
                    'segment_requests': counts['segment'], 'browser_controlled':bool(browser_path), 'obs': obs}


def inner(path, segment, parent_net, guard_port, control_dir=None):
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
        obs_child=OBS_CHILD
        args=[sys.executable, '-c', obs_child, str(Path(__file__).resolve().parent), str(server.server_port), inode, '0', experiment]
        if control_dir:
            directory=Path(control_dir).resolve(strict=True)
            if directory != Path(path).resolve().parent or not directory.name.startswith('newsrs-obs-relay-'):
                raise ValueError('Invalid test control directory')
            anchor="  index=args.index('/usr/bin/python3')"
            if anchor not in obs_child: raise RuntimeError('OBS isolation fixture changed')
            obs_child=obs_child.replace("port=sys.argv[2];network=sys.argv[3];soak=int(sys.argv[4]);program=sys.argv[5]",
                                        "port=sys.argv[2];network=sys.argv[3];soak=int(sys.argv[4]);program=sys.argv[5];control_path=sys.argv[6]",1)
            obs_child=obs_child.replace(anchor,"  mount=args.index('--clearenv');args[mount:mount]=['--bind',control_path,'/work/control']\n"+anchor,1)
            args[2]=obs_child;args.append(str(directory))
        child = subprocess.run(args,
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
    parser.add_argument('--control-dir')
    args = parser.parse_args()
    inner(args.inner, args.segment, args.parent_net, args.guard_port, args.control_dir)
