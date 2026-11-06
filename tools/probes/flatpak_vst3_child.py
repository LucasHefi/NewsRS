#!/usr/bin/env python3
"""Exercise a VST3 subprocess in a disposable Flatpak installation.

This is an integration experiment, not a security boundary for arbitrary
plugins. It uses only copies of explicitly hash-verified test binaries.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import signal
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

APP_ID = 'io.github.LucasHefi.NewsRS'
CLASS_ID = '647370206B31732020202020756E7363'

GUARD = r'''
import os, socket, sys
from pathlib import Path
host, plugin, leak, operation = map(Path, sys.argv[1:5])
port = int(sys.argv[5])
uid = int(sys.argv[6])
safe = (os.getuid() == uid and os.environ.get('HOME') == '/tmp'
        and not any(os.environ.get(k) for k in ('DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS',
            'DBUS_SYSTEM_BUS_ADDRESS','PULSE_SERVER','PIPEWIRE_REMOTE','PIPEWIRE_RUNTIME_DIR'))
        and not any(Path(p).exists() for p in ('/run/dbus/system_bus_socket', '/dev/snd', '/dev/dri',
            '/dev/nvidia0', f'/run/user/{uid}/bus', f'/run/user/{uid}/doc'))
        and host.is_file() and plugin.is_dir() and not leak.exists())
with socket.socket() as probe:
    probe.settimeout(.5)
    connected = probe.connect_ex(('127.0.0.1', port)) == 0
if connected:
    os.write(1, b'NRSV3_GUARD_NETWORK')
    raise SystemExit(97)
for path in (host, plugin / 'newsrs-write-check'):
    try:
        if path == host:
            fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW)
        else:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        if path != host: path.unlink()
        safe = False
    except OSError:
        pass
for fd in os.listdir('/proc/self/fd'):
    if int(fd) > 2:
        try: os.readlink('/proc/self/fd/' + fd); safe = False
        except FileNotFoundError: pass
if not safe:
    os.write(1, b'NRSV3_GUARD_REJECTED')
    raise SystemExit(97)
os.execv(str(host), [str(host), str(plugin), str(operation)])
'''


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def child(source: Path, port: int, use_newsrs_api: bool, use_browser: bool, use_realtime: bool, use_live_bridge: bool):
    data = Path(os.environ['XDG_DATA_HOME'])
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-child-', dir=data) as directory:
        root = Path(directory)
        host, plugin, leak = root / 'vst3-host', root / 'lsp-plugins.vst3', root / 'private-marker'
        shutil.copyfile(source / 'vst3-host', host); host.chmod(0o500)
        shutil.copytree(source / plugin.name, plugin)
        leak.write_text('synthetic private marker')
        with socket.socket() as check:
            check.settimeout(1)
            if check.connect_ex(('127.0.0.1', port)) != 0:
                raise RuntimeError('The parent cannot reach the local negative-control listener.')

        base = ['/usr/bin/flatpak-spawn', '--sandbox', '--no-network', '--watch-bus', '--directory=/tmp',
                '--sandbox-expose-path-ro=' + str(host), '--sandbox-expose-path-ro=' + str(plugin)]
        clean = ['/usr/bin/env', '-i', 'HOME=/tmp', 'PATH=/usr/bin:/bin', 'LANG=C.UTF-8',
                 '/usr/bin/python3', '-I', '-S', '-c', GUARD]

        def run(operation, payload=b'', *, expose_leak=False, unconfined=False):
            options = list(base)
            if expose_leak:
                options.append('--sandbox-expose-path-ro=' + str(leak))
            if unconfined:
                options.remove('--sandbox'); options.remove('--no-network')
            return subprocess.run(options + clean + [str(host), str(plugin), str(leak), operation, str(port), str(os.getuid())],
                                  input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)

        forbidden = run('--list', expose_leak=True)
        inherited = run('--list', unconfined=True)
        if ((forbidden.returncode, forbidden.stdout) != (97, b'NRSV3_GUARD_REJECTED')
                or (inherited.returncode, inherited.stdout) != (97, b'NRSV3_GUARD_NETWORK')):
            raise RuntimeError('Deliberately weakened isolation was not rejected before loading the plugin.')
        listing = run('--list')
        if listing.returncode or listing.stdout[:8] != b'NRSV3L\x01\x00':
            raise RuntimeError(f'Guarded VST3 class scan failed: {listing.returncode} {listing.stderr.decode(errors="replace")[-500:]}')
        count, = struct.unpack_from('<I', listing.stdout, 8)
        if not 1 <= count <= 512 or CLASS_ID.encode() not in listing.stdout:
            raise RuntimeError('Expected LSP Compressor Stereo class was not found.')
        frames = 1024
        samples = [.2 * math.sin(2 * math.pi * (440 if channel == 0 else 660) * frame / 48000)
                   for frame in range(frames) for channel in (0, 1)]
        payload = b''.join(struct.pack('<I', 512) + struct.pack('<1024f', *samples[i:i+1024])
                           for i in range(0, len(samples), 1024)) + struct.pack('<I', 0)
        processed = run(CLASS_ID, payload)
        data = processed.stdout
        if processed.returncode or data[:8] != b'NRSV3\x02\x00\x00':
            raise RuntimeError(f'Guarded stereo processing failed: {processed.returncode} {processed.stderr.decode(errors="replace")[-500:]}')
        latency, = struct.unpack_from('<I', data, 8)
        position = 12; output = []
        for _ in range(2):
            if struct.unpack_from('<I', data, position)[0] != 512:
                raise RuntimeError('Unexpected audio block size.')
            position += 4
            output.extend(struct.unpack_from('<1024f', data, position)); position += 4096
        if position != len(data) or not all(math.isfinite(value) and abs(value) < 4 for value in output):
            raise RuntimeError('Invalid stereo output.')
        rms = [math.sqrt(sum(v*v for v in output[channel::2]) / frames) for channel in (0, 1)]
        if not all(value > .001 for value in rms):
            raise RuntimeError('The test output was silent.')
        # Killing only our own portal client must not leave its child alive.
        sleeper = subprocess.Popen(base + ['/usr/bin/python3', '-c',
            "import os,time;os.write(1,b'R');time.sleep(4);os.write(1,b'L')"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            ready, _, _ = select.select([sleeper.stdout], [], [], 20)
            if not ready or os.read(sleeper.stdout.fileno(), 1) != b'R':
                raise RuntimeError('The lifecycle probe did not start.')
            sleeper.kill(); sleeper.wait(timeout=5)
            closed, _, _ = select.select([sleeper.stdout], [], [], 7)
            if not closed or os.read(sleeper.stdout.fileno(), 1) != b'':
                raise RuntimeError('The subprocess survived its portal client.')
        finally:
            if sleeper.poll() is None:
                sleeper.kill(); sleeper.wait(timeout=5)
            sleeper.stdout.close()
        report = {'ok': True, 'app_data_staging': True, 'private_marker_rejected': True,
                          'unconfined_control_rejected': True, 'loopback_listener_reachable_from_parent': True,
                          'network_and_bus_excluded_by_guard': True, 'host_and_plugin_read_only': True,
                          'child_exited_after_client_killed': True,
                          'classes': count, 'class_id': CLASS_ID, 'frames': frames, 'channels': 2,
                          'latency_samples': latency, 'output_rms': rms}
        if use_newsrs_api:
            report['newsrs_api'] = check_newsrs_api(source, root, port, leave_browser_snapshot=use_browser)
        if use_realtime:
            report['realtime_pcm'] = check_realtime_pcm(host, plugin, root)
        if use_live_bridge:
            report['live_bridge'] = check_live_bridge(report['newsrs_api'])
        if use_browser:
            check_browser_server(report['newsrs_api']['host_path'], report['newsrs_api']['plugin_path'],
                                 report['newsrs_api']['track_id'])
        if use_newsrs_api:
            for key in ('host_path', 'plugin_path', 'track_id'):
                report['newsrs_api'].pop(key, None)
        print(json.dumps(report, indent=2))


def check_live_bridge(info):
    """Use the packaged manager and portal effect with a synthetic PCM sink."""
    import http.client
    from fastapi.testclient import TestClient
    from newsrs.main import app
    import newsrs.obs_hls_runtime as runtime

    data = Path(os.environ['NEWSRS_DATA_DIR']).resolve(strict=True)
    fake_encoder = data / 'pcm-test-encoder'
    fake_encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    fake_encoder.chmod(0o700)
    original_verify = runtime.verify_ffmpeg
    runtime.verify_ffmpeg = lambda _path: True
    client = TestClient(app, client=('127.0.0.1', 12345))
    connection = None
    try:
        def checked(response, expected=200):
            if response.status_code != expected:
                raise RuntimeError(f'Live API returned {response.status_code}: {response.text[:300]}')
            return response.json()
        playlist = checked(client.get('/api/v1/playlist'))
        checked(client.post('/api/v1/playlist/entries', json={'artifact_id':info['track_id'], 'expected_revision':playlist['revision']}), 201)
        scanned = checked(client.post('/api/v1/vst3/scan', json={'host_path':info['host_path'], 'plugin_path':info['plugin_path'], 'confirmed':True}))
        config = {'host_path':info['host_path'], 'plugin_path':info['plugin_path'], 'class_id':CLASS_ID,
                  'snapshot_signature':scanned['snapshot_signature'], 'parameters':[{'id':536350147, 'value':.3}], 'confirmed':True}
        started = checked(client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,
                          'ffmpeg_path':str(fake_encoder), 'live_vst3':config}))
        connection = http.client.HTTPConnection('127.0.0.1', started['port'], timeout=40)
        connection.request('GET', '/live/audio.ts'); response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError('Live connection was rejected.')
        output = response.read(1024 * 4)
        status = checked(client.get('/api/v1/obs/hls-bridge/live-effect-status'))
        if len(output) != 4096 or output == struct.pack('<' + 'h' * 2048, *([6000, -6000] * 1024)) or status['state'] != 'active':
            raise RuntimeError('Packaged live effect did not change the synthetic PCM.')
        connection.close(); connection = None
        checked(client.post('/api/v1/obs/hls-bridge/stop'))
        if any(data.glob('newsrs-vst3-snapshot-*')):
            raise RuntimeError('Live effect snapshot was not removed.')
        return {'backend_from_bundle':True, 'managed_bridge':True, 'portal_effect':True,
                'frames':1024, 'channels':2, 'audio_changed':True, 'reported':status,
                'synthetic_pcm_sink':True, 'snapshot_removed':True}
    finally:
        if connection is not None: connection.close()
        runtime.manager.stop()
        runtime.verify_ffmpeg = original_verify


def check_realtime_pcm(host: Path, plugin: Path, root: Path):
    """Run the packaged adapter through the Flatpak portal on synthetic audio."""
    sys.path.insert(0, '/app/lib/newsrs/python')
    import newsrs
    from newsrs.vst3_live_pcm import Vst3LivePCM
    from newsrs.vst3_snapshot import stage_vst3
    if not Path(newsrs.__file__).resolve().is_relative_to(Path('/app/lib/newsrs/python')):
        raise RuntimeError('The packaged NewsRS backend was not loaded.')
    data = Path(os.environ['NEWSRS_DATA_DIR']).resolve(strict=True)
    if not data.is_relative_to(root.resolve(strict=True)):
        raise RuntimeError('Realtime test data are not disposable.')
    samples = [round(.7*32767*math.sin(2*math.pi*(440 if c == 0 else 660)*i/48000))
               for i in range(4800) for c in (0, 1)]
    pcm = struct.pack('<' + 'h'*len(samples), *samples)
    changed = False
    # The browser scenario may intentionally retain a separate crash fixture.
    # This operation must remove its own snapshots without deleting that one.
    existing_snapshots = {path.name for path in data.glob('newsrs-vst3-snapshot-*')}
    start = time.monotonic()
    with stage_vst3(host, plugin) as staged:
        with Vst3LivePCM(staged['host'], staged['plugin'], CLASS_ID,
                         parameters=[{'id':536350147, 'value':.6}]) as effect:
            for _ in range(10):
                output = effect.process(pcm)
                if len(output) != len(pcm): raise RuntimeError('Realtime PCM length changed.')
                changed |= output != pcm
            clipped, latency = effect.clipped_samples, effect.latency_frames
    if not changed or {path.name for path in data.glob('newsrs-vst3-snapshot-*')} != existing_snapshots:
        raise RuntimeError('Realtime effect failed or left a snapshot.')
    return {'backend_from_bundle':True, 'portal_isolation_checked':True, 'chunks':10,
            'frames':48000, 'sample_rate':48000, 'audio_changed':changed,
            'clipped_samples':clipped, 'effect_reported_latency_frames':latency,
            'completed_snapshot_removed':True, 'elapsed_seconds':round(time.monotonic()-start,3)}


def check_newsrs_api(source: Path, root: Path, port: int, *, leave_browser_snapshot=False):
    """Exercise the actual packaged API using only a synthetic local fixture."""
    import wave
    from uuid import uuid4

    sys.path.insert(0, '/app/lib/newsrs/python')
    import newsrs
    from fastapi.testclient import TestClient
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue, JobSpec
    from newsrs.main import app
    from newsrs.migrate import upgrade_database
    from newsrs.rss_fetch import FeedResponse
    import newsrs.refresh as refresh
    if not Path(newsrs.__file__).resolve().is_relative_to(Path('/app/lib/newsrs/python')):
        raise RuntimeError('The packaged NewsRS backend was not loaded.')
    data = root / 'newsrs-data'; data.mkdir(mode=0o700)
    os.environ['NEWSRS_DATA_DIR'] = str(data)
    inputs = data / 'test-vst3'; inputs.mkdir(mode=0o700)
    test_host = inputs / 'vst3-host'; shutil.copyfile(source / 'vst3-host', test_host); test_host.chmod(0o500)
    test_plugin = inputs / 'lsp-plugins.vst3'; shutil.copytree(source / 'lsp-plugins.vst3', test_plugin)
    database = data / 'newsrs.sqlite3'; upgrade_database(database)
    client = TestClient(app, client=('127.0.0.1', 12345))
    def checked(response, expected=200):
        if response.status_code != expected:
            raise RuntimeError(f'NewsRS API returned {response.status_code}: {response.text[:500]}')
        return response
    feed = checked(client.post('/api/v1/feeds', json={'title':'Zkušební zdroj','url':'https://example.org/rss'}), 201).json()
    refresh.fetch_feed = lambda url, **_kw: FeedResponse(200, b'<rss><channel><item><guid>1</guid><title>Zprava</title></item></channel></rss>', None, None, url)
    checked(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
    article = checked(client.get('/api/v1/articles')).json()[0]
    checked(client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision':'selected'}))
    lyric = checked(client.post('/api/v1/lyrics', json={'article_id':article['id'],
        'article_revision_id':article['current_revision_id'],'title':'Píseň','body':'Sloka'}), 201).json()
    lyric = checked(client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id':lyric['current']['id']})).json()
    engine = create_sqlite_engine(database)
    try:
        queue = JobQueue(engine)
        job, _ = queue.enqueue('synthetic-vst3', JobSpec(lyric['current']['id'], 'yue2', 'model', 10, 42))
        lease = queue.claim()
        folder = data / 'music-artifacts'; folder.mkdir(mode=0o700)
        audio = folder / f'{job.id}.wav'
        with wave.open(str(audio), 'wb') as writer:
            writer.setnchannels(2); writer.setsampwidth(2); writer.setframerate(48000)
            writer.writeframes(struct.pack('<' + 'h' * 2048, *([6000, -6000] * 1024)))
        raw = audio.read_bytes()
        queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                              {'bytes':len(raw),'frames':1024,'sample_rate':48000,'channels':2,'sample_width':2})
        checked(client.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision':'approved','expected_sequence':0}), 201)
        status = checked(client.get('/api/v1/vst3/status')).json()
        if status.get('available') is not True:
            raise RuntimeError('VST3 is unavailable in the packaged backend.')
        request = {'host_path':str(test_host),'plugin_path':str(test_plugin),'confirmed':True}
        scanned = checked(client.post('/api/v1/vst3/scan', json=request)).json()
        if not any(entry['class_id'] == CLASS_ID for entry in scanned['classes']):
            raise RuntimeError('Expected LSP effect is absent from the API scan.')
        request.update({'class_id':CLASS_ID,'snapshot_signature':scanned['snapshot_signature']})
        values = checked(client.post('/api/v1/vst3/parameters', json=request)).json()['parameters']
        if not any(value['title'] == 'Input gain' for value in values):
            raise RuntimeError('Expected LSP parameter is absent from the API scan.')
        request.update({'artifact_id':job.id,'expected_decision_sequence':1,'tail_seconds':1})
        preview = checked(client.post('/api/v1/vst3/preview', json=request))
        if preview.headers.get('x-newsrs-tail-seconds') != '1':
            raise RuntimeError('The preview did not confirm the selected tail.')
        request['request_id'] = str(uuid4())
        saved = checked(client.post('/api/v1/vst3/render', json=request)).json()
        if saved['status'] != 'draft' or saved['tail_seconds'] != 1:
            raise RuntimeError('The VST3 output is not the expected draft.')
        output = checked(client.get(f"/api/v1/tracks/{saved['artifact_id']}/audio")).content
        if len(output) <= len(raw) or audio.read_bytes() != raw:
            raise RuntimeError('Unexpected output length or modified source audio.')
        if any(data.glob('newsrs-vst3-snapshot-*')):
            raise RuntimeError('Completed VST3 operations left a temporary snapshot.')
        check_parent_crash(data, port)
        if not any(data.glob('newsrs-vst3-snapshot-*')):
            raise RuntimeError('The synthetic crash fixture did not leave its expected snapshot.')
        page = checked(client.get('/api/v1/vst3/snapshots')).json()
        if not page['supported'] or page['busy'] or len(page['items']) != 1 or page['items'][0]['state'] != 'ready':
            raise RuntimeError('The crashed snapshot was not safely recognised.')
        item = page['items'][0]; path = '/api/v1/vst3/snapshots/' + item['name'] + '/remove'
        checked(client.post(path, json={'confirmed':False,'token':item['token']}), 422)
        checked(client.post(path, json={'confirmed':True,'token':'0' * 32 if item['token'] != '0' * 32 else '1' * 32}), 409)
        if not (data / item['name']).exists():
            raise RuntimeError('An unconfirmed or changed cleanup removed the snapshot.')
        checked(client.post(path, json={'confirmed':True,'token':item['token']}))
        if (data / item['name']).exists() or audio.read_bytes() != raw or not test_host.is_file() or not test_plugin.is_dir():
            raise RuntimeError('Cleanup did not preserve the original inputs.')
        if leave_browser_snapshot:
            check_parent_crash(data, port)
        return {'status_available':True,'classes':len(scanned['classes']),'parameters':len(values),'track_id':job.id,
                'host_path':str(test_host),'plugin_path':str(test_plugin),'inputs_from_app_data':True,
                'preview_created':True,'saved_as_draft':True,'tail_seconds':saved['tail_seconds'],
                'source_unchanged':True,'backend_from_bundle':True,'child_exited_after_parent_crash':True,
                'completed_snapshots_removed':True,'crash_snapshot_explicitly_removed':True,
                'unconfirmed_and_changed_cleanup_rejected':True}
    finally:
        engine.dispose()


def check_parent_crash(data: Path, port: int):
    """Kill a disposable backend parent while its guarded child is alive."""
    host = data / 'synthetic-slow-host'
    if not host.exists():
        host.write_text("#!/usr/bin/python3\nimport os,time\nos.write(1,b'R')\ntime.sleep(4)\nos.write(1,b'L')\n")
        host.chmod(0o500)
    plugin = data / 'synthetic.vst3'; plugin.mkdir(mode=0o700, exist_ok=True)
    (plugin / 'test').write_text('synthetic')
    script = '''import subprocess,sys
sys.path.insert(0,'/app/lib/newsrs/python')
from newsrs.vst3_snapshot import stage_vst3
from newsrs.vst3_process import _command
with stage_vst3(sys.argv[1],sys.argv[2]) as staged:
 p=subprocess.Popen(_command(staged['host'],staged['plugin'],'--list',test_port=int(sys.argv[3])),
                    stdin=subprocess.DEVNULL,stdout=sys.stdout,stderr=subprocess.DEVNULL,start_new_session=True)
 p.wait(timeout=20)
'''
    parent = subprocess.Popen([sys.executable,'-I','-S','-c',script,str(host),str(plugin),str(port)],
                              stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    try:
        ready, _, _ = select.select([parent.stdout], [], [], 25)
        if not ready or os.read(parent.stdout.fileno(), 1) != b'R':
            raise RuntimeError('The guarded parent-crash probe did not start.')
        parent.kill(); parent.wait(timeout=5)
        closed, _, _ = select.select([parent.stdout], [], [], 7)
        if not closed or os.read(parent.stdout.fileno(), 1) != b'':
            raise RuntimeError('The guarded child survived its backend parent.')
    finally:
        if parent.poll() is None:
            parent.kill(); parent.wait(timeout=5)
        parent.stdout.close(); parent.stderr.close()


def check_browser_server(host: str, plugin: str, track: str):
    import uvicorn
    from newsrs.local_ui import mount_web
    from newsrs.main import app
    listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
    origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin = origin
    mount_web(app, Path('/app/share/newsrs/web'))
    server = uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False))
    worker = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started:
            if not worker.is_alive() or time.monotonic() > deadline:
                raise RuntimeError('Packaged NewsRS HTTP server did not start.')
            time.sleep(.05)
        print(json.dumps({'browser_ready':True, 'origin':origin,'host':host,'plugin':plugin,'track':track}), flush=True)
        if not sys.stdin.readline():
            raise RuntimeError('Browser test did not report completion.')
    finally:
        server.should_exit = True; worker.join(timeout=15); listener.close()
        if worker.is_alive():
            raise RuntimeError('Packaged NewsRS HTTP server did not stop.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-flatpak-vst3', action='store_true')
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--bundle-sha256')
    parser.add_argument('--host', type=Path)
    parser.add_argument('--host-sha256')
    parser.add_argument('--plugin', type=Path)
    parser.add_argument('--plugin-sha256')
    parser.add_argument('--probe-newsrs-api', action='store_true')
    parser.add_argument('--probe-realtime', action='store_true')
    parser.add_argument('--probe-live-bridge', action='store_true')
    parser.add_argument('--probe-browser', action='store_true')
    parser.add_argument('--probe-live-check-browser', action='store_true')
    parser.add_argument('--test-pinned-selection', action='store_true')
    parser.add_argument('--chromium', type=Path)
    parser.add_argument('--child-source', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--child-port', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.probe_live_check_browser and not args.probe_browser:
        parser.error('Live check test requires --probe-browser.')
    if args.test_pinned_selection and not args.probe_browser:
        parser.error('Pinned selection test requires --probe-browser.')
    if args.child_source is not None:
        if args.child_port is None or not Path('/.flatpak-info').is_file():
            parser.error('Child must run inside the disposable Flatpak.')
        if args.probe_browser and not args.probe_newsrs_api:
            parser.error('The browser test requires the NewsRS API test.')
        if args.probe_realtime and not args.probe_newsrs_api:
            parser.error('Realtime test requires the NewsRS API test.')
        child(args.child_source, args.child_port, args.probe_newsrs_api, args.probe_browser, args.probe_realtime, args.probe_live_bridge)
        return
    if not args.run_isolated_flatpak_vst3 or any(x is None for x in (args.bundle, args.bundle_sha256, args.host, args.host_sha256, args.plugin, args.plugin_sha256)):
        parser.error('Explicit test opt-in and all three paths and hashes are required.')
    if args.probe_browser and (not args.probe_newsrs_api or args.chromium is None or not args.chromium.is_absolute()):
        parser.error('The browser test needs --probe-newsrs-api and an absolute --chromium path.')
    if args.probe_realtime and not args.probe_newsrs_api:
        parser.error('The realtime test needs --probe-newsrs-api.')
    if args.probe_live_bridge and (not args.probe_newsrs_api or args.probe_browser):
        parser.error('The live bridge test needs --probe-newsrs-api without --probe-browser.')
    bundle, host, plugin = (path.resolve(strict=True) for path in (args.bundle, args.host, args.plugin))
    binary = plugin / 'Contents/x86_64-linux' / (plugin.stem + '.so')
    if plugin.name != 'lsp-plugins.vst3':
        parser.error('This test expects the known LSP bundle.')
    for path, expected in ((bundle, args.bundle_sha256), (host, args.host_sha256), (binary, args.plugin_sha256)):
        if not re.fullmatch('[a-f0-9]{64}', expected) or digest(path) != expected:
            parser.error('An explicitly selected file hash did not match.')
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-vst3-') as directory, socket.socket() as sentinel:
        root = Path(directory); env = {'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8'}
        for key, name in (('HOME','home'), ('XDG_DATA_HOME','data'), ('XDG_CONFIG_HOME','config'),
                          ('XDG_CACHE_HOME','cache'), ('XDG_RUNTIME_DIR','runtime'), ('FLATPAK_USER_DIR','flatpak')):
            path = root / name; path.mkdir(mode=0o700); env[key] = str(path)
        source = root / 'source'; source.mkdir(mode=0o700)
        shutil.copyfile(host, source / 'vst3-host'); (source / 'vst3-host').chmod(0o500)
        shutil.copytree(plugin, source / plugin.name, symlinks=False)
        shutil.copyfile(Path(__file__).resolve(), source / 'probe.py')
        sentinel.bind(('127.0.0.1', 0)); sentinel.listen(8)
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related','--no-deps',
                        '--assumeyes',str(bundle)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, check=True, timeout=90)
        no_bus = None
        if args.probe_newsrs_api:
            code = ("import sys,json;sys.path.insert(0,'/app/lib/newsrs/python');"
                    "from newsrs.vst3_api import _available;print(json.dumps({'available':_available()}))")
            absent = subprocess.run(['dbus-run-session','--','flatpak','run','--user','--branch=prototype',
                '--no-session-bus','--nodevice=all','--nosocket=x11','--nosocket=wayland','--nosocket=pulseaudio',
                '--command=/usr/bin/python3', APP_ID, '-c', code], env=env, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=60, check=True)
            no_bus = json.loads(absent.stdout)
            if no_bus != {'available': False}:
                raise RuntimeError('VST3 was offered while the session bus was unavailable.')
        cmd = ['dbus-run-session','--','flatpak','run','--user','--branch=prototype','--session-bus',
               '--nodevice=all','--nosocket=x11','--nosocket=wayland','--nosocket=pulseaudio',
               f'--filesystem={source}:ro','--command=/usr/bin/python3', APP_ID, str(source / 'probe.py'),
               '--child-source', str(source), '--child-port', str(sentinel.getsockname()[1])]
        if args.probe_newsrs_api:
            cmd.append('--probe-newsrs-api')
        if args.probe_realtime:
            cmd.append('--probe-realtime')
        if args.probe_live_bridge:
            cmd.append('--probe-live-bridge')
        if args.probe_browser:
            cmd.append('--probe-browser')
            process = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, start_new_session=True)
            try:
                ready, _, _ = select.select([process.stdout], [], [], 120)
                if not ready:
                    raise RuntimeError('Flatpak browser fixture did not become ready.')
                line = process.stdout.readline()
                if not line:
                    raise RuntimeError('Flatpak browser fixture exited before becoming ready: ' + process.stderr.read()[-3000:])
                config = json.loads(line)
                if config.get('browser_ready') is not True:
                    raise RuntimeError('Unexpected Flatpak browser fixture output.')
                config['chromium'] = str(args.chromium.resolve(strict=True))
                config['test_pinned_selection'] = args.test_pinned_selection
                config['test_live_check'] = args.probe_live_check_browser
                browser_env = os.environ.copy()
                browser = subprocess.run(['node', str(Path(__file__).with_name('flatpak_vst3_browser.cjs'))],
                    env=browser_env, input=json.dumps(config), capture_output=True, text=True, timeout=180)
                if browser.returncode:
                    raise RuntimeError('Browser test failed: ' + browser.stderr[-2000:])
                browser_result = json.loads(browser.stdout)
                stdout, stderr = process.communicate(input='done\n', timeout=30)
                result = subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.communicate(timeout=10)
        else:
            result = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, timeout=150)
        if result.returncode:
            raise RuntimeError(f'Disposable Flatpak test failed: {result.stderr[-2000:]}')
        report = json.loads(result.stdout)
        if report.get('ok') is not True:
            raise RuntimeError('Unexpected Flatpak test result.')
        if args.probe_browser:
            if browser_result.get('ok') is not True:
                raise RuntimeError('Unexpected browser result.')
            report['browser'] = browser_result
        if args.probe_newsrs_api:
            report['portal_unavailable_reported'] = True
        report.update({'bundle_sha256': args.bundle_sha256, 'host_sha256': args.host_sha256,
                       'plugin_binary_sha256': args.plugin_sha256, 'temporary_installation': True,
                       'system_configuration_changed': False, 'actual_audio_device_used': False})
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
