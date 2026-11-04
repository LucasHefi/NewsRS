#!/usr/bin/env python3
"""Opt-in packaged Flatpak OBS status check through a test-only local relay."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / 'tools/probes/obs_runtime_isolation.py'
APP_ID = 'io.github.LucasHefi.NewsRS'
CLIENT = r'''
import asyncio, json, sys, os, tempfile
from uuid import uuid4
from fastapi.testclient import TestClient
from newsrs.main import app
settings=json.loads(sys.stdin.readline())
async def fixture(operation):
    from websockets.asyncio.client import connect
    from newsrs.obs_status import _dictionary, _receive, _send, _token
    async with connect(f"ws://127.0.0.1:{settings['port']}",proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
        hello=await _receive(ws); auth=_dictionary(_dictionary(hello.get('d')).get('authentication'))
        await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(settings['password'],auth['salt'],auth['challenge']),'eventSubscriptions':0}})
        if (await _receive(ws)).get('op') != 2: raise RuntimeError('Test authentication failed')
        async def call(kind,data=None):
            if kind not in ('GetStreamStatus','GetRecordStatus','CreateInput','CreateSourceFilter','RemoveInput','SetVideoSettings'): raise RuntimeError('Unexpected test operation')
            req={'requestType':kind,'requestId':kind}
            if data is not None: req['requestData']=data
            await _send(ws,{'op':6,'d':req}); reply=await _receive(ws); body=_dictionary(reply.get('d'))
            if reply.get('op')!=7 or body.get('requestId')!=kind or _dictionary(body.get('requestStatus')).get('result') is not True: raise RuntimeError('Fixture operation failed: '+kind)
            return _dictionary(body.get('responseData',{}))
        if (await call('GetStreamStatus'))['outputActive'] or (await call('GetRecordStatus'))['outputActive']: raise RuntimeError('Unexpected active output')
        if operation in ('canvas480','canvas360'):
            height=480 if operation=='canvas480' else 360
            await call('SetVideoSettings',{'baseWidth':640,'baseHeight':height,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
            return
        if operation=='create':
            await call('CreateInput',{'sceneName':'Scene','inputName':'NewsRS synthetic VST dialog','inputKind':'ffmpeg_source','inputSettings':{},'sceneItemEnabled':False})
            plugin_settings={'plugin_path':'/work/vst/compressor-stereo.so'} if settings.get('load_vst_fixture') else {}
            await call('CreateSourceFilter',{'sourceName':'NewsRS synthetic VST dialog','filterName':'Synthetic VST filter','filterKind':'vst_filter','filterSettings':plugin_settings})
        elif operation=='remove': await call('RemoveInput',{'inputName':'NewsRS synthetic VST dialog'})
        else: raise RuntimeError('Unknown fixture operation')
if settings.get('fixture_operation'):
    asyncio.run(fixture(settings['fixture_operation']))
    print(json.dumps({'ok':True}))
    raise SystemExit(0)
resize_test=settings.pop('resize_test',False)
browser_resize=settings.pop('browser_resize',False)
if resize_test:
    from newsrs.db import default_database_path
    from newsrs.migrate import upgrade_database
    temp=tempfile.TemporaryDirectory(prefix='newsrs-obs-resize-')
    os.environ['NEWSRS_DATA_DIR']=temp.name
    upgrade_database(default_database_path())
client=TestClient(app,client=('127.0.0.1',1234))
response=client.post('/api/v1/obs/check',json=settings)
wrong=client.post('/api/v1/obs/check',json={'port':settings['port'],'password':'intentionally-wrong-test-password'})
resize=None
if resize_test:
    asyncio.run(fixture('canvas480'))
    visual=client.post('/api/v1/visual/scenes',json={'name':'Syntetická scéna'})
    if visual.status_code!=201:raise RuntimeError('Synthetic scene data failed')
    body={**settings,'visual_scene_id':visual.json()['id'],'operation_id':str(uuid4()),'page_port':12345,'show_current':False,'include_playlist_audio':False,'audio_port':None,'audio_kind':'vlc'}
    created=client.post('/api/v1/obs/create-visual-scene',json=body)
    if created.status_code!=200 or created.json().get('outcome')!='created':raise RuntimeError('Synthetic OBS scene failed')
    asyncio.run(fixture('canvas360'))
    control={**settings,'scene_name':created.json()['scene_name'],'action':'resize_visual','audio_name':None,'audio_port':None,'audio_kind':None}
    p=client.post('/api/v1/obs/scene-control/preview',json=control)
    if p.status_code!=200 or p.json().get('visual',{}).get('state')!='mismatch':raise RuntimeError('Synthetic mismatch missing')
    changed=client.post('/api/v1/obs/scene-control/execute',json={**control,'ticket':p.json()['ticket'],'confirmed':True})
    if changed.status_code!=200 or changed.json().get('outcome')!='changed':raise RuntimeError('Packaged resize failed')
    after=client.post('/api/v1/obs/scene-control/preview',json=control)
    if after.status_code!=200 or after.json().get('visual')!={'state':'match','width':640,'height':360,'base_width':640,'base_height':360}:raise RuntimeError('OBS readback failed')
    resize={'detected_mismatch':True,'confirmed_change':True,'readback':[640,360]}
    if browser_resize:
        asyncio.run(fixture('canvas480'))
        resize['browser_scene']=created.json()['scene_name']
print(json.dumps({'status':response.status_code,'snapshot':response.json(),
                  'wrong_status':wrong.status_code,'wrong_code':wrong.headers.get('x-newsrs-obs-error'),'resize':resize}))
if resize_test: client.close(); temp.cleanup()
'''


class Relay(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, unix_path):
        self.unix_path = unix_path
        super().__init__(('127.0.0.1',0), Handler)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as upstream:
            upstream.settimeout(5)
            upstream.connect(str(self.server.unix_path))
            upstream.settimeout(None)
            peers={self.request:upstream,upstream:self.request}
            while peers:
                readable,_,_=select.select(list(peers),[],[],10)
                if not readable:
                    break
                for source in readable:
                    data=source.recv(65536)
                    if not data:
                        return
                    peers[source].sendall(data)


def browser_check(root, env, port, password, chromium, vst_dialog=False, load_vst_fixture=False, check_render_stats=False, resize_scene=None):
    """Exercise the packaged desktop launcher and real local API in a disposable home."""
    commands = root / 'bin'; commands.mkdir(mode=0o700)
    (commands / 'zenity').write_text('''#!/bin/sh
case "$1" in
 --question) exit 0;;
 --info) : > "$TEST_DIR/ready"; while [ ! -e "$TEST_DIR/stop" ]; do /bin/sleep 0.05; done; exit 0;;
 --error) printf "%s" "$*" > "$TEST_DIR/error"; exit 0;;
 *) exit 1;;
esac
''')
    (commands / 'xdg-open').write_text('#!/bin/sh\nprintf "%s" "$1" > "$TEST_DIR/url"\n')
    for path in commands.iterdir(): path.chmod(0o755)
    app_data = root / 'newsrs-data'
    command = ['flatpak', 'run', '--user', '--branch=prototype', '--sandbox', '--no-session-bus',
               '--share=network', '--nodevice=all', '--nosocket=x11', '--nosocket=wayland', '--nosocket=pulseaudio',
               f'--filesystem={root}:rw', f'--env=NEWSRS_DATA_DIR={app_data}', f'--env=TEST_DIR={root}',
               f'--env=PATH={commands}:/app/bin:/usr/bin:/bin', '--env=PYTHONDONTWRITEBYTECODE=1', APP_ID]
    process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, text=True, start_new_session=True)
    url = None; result = None
    try:
        deadline = time.monotonic() + 30
        while not (root / 'ready').exists() or not (root / 'url').exists():
            if process.poll() is not None:
                raise RuntimeError('Disposable NewsRS Flatpak exited before readiness.')
            if time.monotonic() > deadline: raise RuntimeError('Disposable NewsRS Flatpak startup timed out.')
            time.sleep(.05)
        url = (root / 'url').read_text()
        if not re.fullmatch(r'http://127\.0\.0\.1:\d+', url):
            url = None
            raise RuntimeError('Unexpected disposable NewsRS address.')
        browser = subprocess.Popen(['node', str(ROOT / ('tools/probes/obs_flatpak_resize_browser.cjs' if resize_scene else 'tools/probes/obs_flatpak_status_browser.cjs'))],
            env=os.environ.copy(), text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True)
        try:
            stdout, stderr = browser.communicate(json.dumps({'url':url, 'port':port, 'password':password, 'chromium':str(chromium), 'vst_dialog':vst_dialog, 'load_vst_fixture':load_vst_fixture, 'check_render_stats':check_render_stats, 'resize_scene':resize_scene}) + '\n', timeout=60)
        except BaseException:
            if browser.poll() is None:
                os.killpg(browser.pid, signal.SIGTERM)
                try: browser.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(browser.pid, signal.SIGKILL); browser.communicate(timeout=5)
            raise
        if password in stdout or password in stderr:
            raise RuntimeError('Test credential leaked into browser output.')
        if browser.returncode:
            raise RuntimeError('Disposable browser check failed: ' + stderr[-1200:])
        result = json.loads(stdout)
        if result.get('ok') is not True: raise RuntimeError('Disposable browser check returned invalid result.')
        return result
    finally:
        (root / 'stop').touch()
        try:
            _, stderr = process.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try: _, stderr = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL); _, stderr = process.communicate(timeout=10)
        if password in stderr: raise RuntimeError('Test credential leaked into Flatpak output.')
        if process.returncode != 0: raise RuntimeError('Disposable NewsRS Flatpak did not exit cleanly.')
        if url is not None:
            with socket.socket() as probe:
                probe.settimeout(1)
                if probe.connect_ex(('127.0.0.1', int(url.rsplit(':', 1)[1]))) == 0:
                    raise RuntimeError('Disposable NewsRS listener remained open.')
            if result is not None: result['app_listener_closed'] = True


def inspect_private_filter_window(shared):
    """Query only the disposable Xvfb socket, without the user's desktop."""
    x11 = shared.parent / 'x11'
    parent = shared.parent.lstat(); info = x11.lstat(); endpoint = (x11 / 'X87').lstat()
    # Xvfb changes the socket directory to 0777. Its enclosing temporary
    # directory must remain private, owned by us, and contain only test X87.
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077
            or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or {path.name for path in x11.iterdir()} != {'X87'}
            or not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != os.getuid()):
        raise RuntimeError('Unexpected private test display.')
    prefix = ['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
              '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib',
              '--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev','--tmpfs','/tmp',
              '--ro-bind',str(x11),'/tmp/.X11-unix','--tmpfs','/run','--tmpfs','/home','--tmpfs','/var',
              '--clearenv','--setenv','PATH','/usr/bin:/bin','--setenv','DISPLAY',':87','--setenv','LANG','C.UTF-8',
              '/usr/bin/xwininfo']
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        tree = subprocess.run([*prefix,'-root','-tree'],capture_output=True,text=True,timeout=5,check=True).stdout
        match = re.search(r'(?im)^\s*(0x[0-9a-f]+)\s+"([^"\n]*NewsRS synthetic VST dialog[^"\n]*)"', tree)
        if match:
            details = subprocess.run([*prefix,'-id',match.group(1)],capture_output=True,text=True,timeout=5,check=True).stdout
            if re.search(r'(?m)^\s*Map State:\s*IsViewable\s*$', details):
                return {'source_filter_window_visible':True,'window_title':match.group(2)}
        time.sleep(.1)
    raise RuntimeError('The synthetic OBS filters window was not visible on the private display.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-obs',action='store_true')
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--bundle-sha256',required=True)
    parser.add_argument('--browser-ui',action='store_true')
    parser.add_argument('--check-render-stats',action='store_true')
    parser.add_argument('--check-resize',action='store_true')
    parser.add_argument('--browser-resize',action='store_true')
    parser.add_argument('--browser-vst-dialog',action='store_true')
    parser.add_argument('--load-vst-fixture',action='store_true')
    parser.add_argument('--chromium',type=Path)
    args=parser.parse_args()
    if not args.run_isolated_obs:
        parser.error('Explicit isolated OBS opt-in is required.')
    if args.browser_vst_dialog and not args.browser_ui:
        parser.error('The VST dialog fixture requires --browser-ui.')
    if args.browser_resize and (not args.check_resize or not args.browser_ui or args.browser_vst_dialog or args.check_render_stats):
        parser.error('Resize UI requires --check-resize and --browser-ui without other browser modes.')
    if args.check_render_stats and not args.browser_ui:
        parser.error('The rendering statistics check requires --browser-ui.')
    if args.load_vst_fixture and not args.browser_vst_dialog:
        parser.error('The VST plugin fixture requires --browser-vst-dialog.')
    if args.browser_ui and (not args.chromium or not args.chromium.is_absolute() or not args.chromium.is_file()):
        parser.error('The browser check requires an absolute Chromium executable.')
    bundle=args.bundle.resolve(strict=True)
    if len(args.bundle_sha256)!=64 or hashlib.sha256(bundle.read_bytes()).hexdigest()!=args.bundle_sha256:
        raise ValueError('Unexpected Flatpak bundle hash.')
    control=subprocess.run([sys.executable,str(OBS),'--negative-control'],stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE,text=True,timeout=30,check=True)
    if json.loads(control.stdout).get('negative_control_pass') is not True:
        raise RuntimeError('Isolation negative control failed; OBS was not started.')
    if args.load_vst_fixture:
        control=subprocess.run([sys.executable,str(OBS),'--vst-negative-control'],stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE,text=True,timeout=30,check=True)
        if json.loads(control.stdout).get('vst_negative_control_pass') is not True:
            raise RuntimeError('VST negative control failed; OBS was not started.')
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-obs-direct-') as temporary:
        root=Path(temporary)
        paths={name:root/name for name in ('home','data','config','cache','runtime','installation')}
        for path in paths.values():path.mkdir(mode=0o700)
        env={'HOME':str(paths['home']),'XDG_DATA_HOME':str(paths['data']),
             'XDG_CONFIG_HOME':str(paths['config']),'XDG_CACHE_HOME':str(paths['cache']),
             'XDG_RUNTIME_DIR':str(paths['runtime']),'FLATPAK_USER_DIR':str(paths['installation']),
             'DBUS_SESSION_BUS_ADDRESS':'unix:path=/nonexistent','PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related',
                        '--no-deps','--assumeyes',str(bundle)],env=env,stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=90)
        location=subprocess.run(['flatpak','info','--user','--show-location',APP_ID,'prototype'],
                                env=env,stdout=subprocess.PIPE,text=True,check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(paths['installation'].resolve()):
            raise RuntimeError('Flatpak installation is not disposable.')
        obs=subprocess.Popen([sys.executable,str(OBS),'--obs-direct-vst-dialog' if args.load_vst_fixture else '--obs-direct-bridge'],stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1,close_fds=True)
        try:
            if not select.select([obs.stdout],[],[],30)[0]:raise RuntimeError('OBS isolation probe did not start.')
            shared=Path(json.loads(obs.stdout.readline())['shared'])
            info=shared.lstat()
            if (shared.name!='shared' or not shared.parent.name.startswith('newsrs-obs-runtime-check-')
                    or shared.parent.parent!=Path(tempfile.gettempdir()) or not stat.S_ISDIR(info.st_mode)
                    or info.st_uid!=os.getuid() or info.st_mode & 0o077):
                raise RuntimeError('Unexpected shared test directory.')
            ready=shared/'ready.json'
            deadline=time.monotonic()+40
            while not ready.is_file():
                if obs.poll() is not None:raise RuntimeError('Isolated OBS exited before readiness.')
                if time.monotonic()>deadline:raise RuntimeError('Isolated relay did not become ready.')
                time.sleep(.05)
            info=ready.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink!=1:
                raise RuntimeError('Unsafe test configuration.')
            settings=json.loads(ready.read_text())
            ready.unlink()
            password=settings['password']
            if not isinstance(password,str) or not password:raise RuntimeError('Invalid test password.')
            unix=shared/'obs-relay.sock'
            info=unix.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
                raise RuntimeError('Unsafe isolated relay socket.')
            with Relay(unix) as relay:
                thread=threading.Thread(target=relay.serve_forever,daemon=True)
                thread.start()
                try:
                    port=relay.server_address[1]
                    command=['flatpak','run','--user','--branch=prototype','--sandbox','--no-session-bus',
                             '--share=network','--nosocket=x11','--nosocket=wayland','--nosocket=pulseaudio',
                             '--nodevice=all','--env=PYTHONPATH=/app/lib/newsrs/python',
                             '--command=python3',APP_ID,'-c',CLIENT]
                    client=subprocess.run(command,env=env,input=json.dumps({'port':port,'password':password,'resize_test':args.check_resize,'browser_resize':args.browser_resize})+'\n',
                                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=35,check=True)
                    if password in client.stdout or password in client.stderr:
                        raise RuntimeError('Test credential leaked into output.')
                    result=json.loads(client.stdout)
                    snapshot=result['snapshot']
                    ok=(result['status']==200 and snapshot['active'] is False and snapshot['port']==port
                        and snapshot['obs_version']=='33.0.1' and result['wrong_status']==502
                        and result['wrong_code']=='authentication')
                    if args.check_resize:
                        resize=result.get('resize') or {}
                        ok=ok and resize.get('detected_mismatch') is True and resize.get('confirmed_change') is True and resize.get('readback')==[640,360]
                        if args.browser_resize: ok=ok and bool(re.fullmatch(r'NewsRS scéna [a-f0-9]{32}',resize.get('browser_scene','')))
                    if args.check_render_stats:
                        stats=snapshot.get('render_stats')
                        ok=ok and isinstance(stats,dict) and isinstance(stats.get('active_fps'),(int,float)) and stats['active_fps']>=0
                    if ok and args.browser_vst_dialog:
                        fixture=subprocess.run(command,env=env,input=json.dumps({'port':port,'password':password,'fixture_operation':'create','load_vst_fixture':args.load_vst_fixture})+'\n',
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=20,check=True)
                        if password in fixture.stdout or password in fixture.stderr or json.loads(fixture.stdout).get('ok') is not True:
                            raise RuntimeError('VST fixture creation failed.')
                    browser_result = browser_check(root, env, port, password, args.chromium, args.browser_vst_dialog, args.load_vst_fixture, args.check_render_stats, resize.get('browser_scene') if args.browser_resize else None) if ok and args.browser_ui else None
                    if args.browser_ui and browser_result is None: raise RuntimeError('Browser check did not run.')
                    if args.browser_vst_dialog:
                        browser_result.update(inspect_private_filter_window(shared))
                    if args.load_vst_fixture:
                        (shared/'vst-map-request').touch()
                        evidence=shared/'vst-maps.json'; deadline=time.monotonic()+5
                        while not evidence.is_file() and time.monotonic()<deadline: time.sleep(.05)
                        if not evidence.is_file(): raise RuntimeError('VST map check timed out.')
                        mapped=json.loads(evidence.read_text())
                        if mapped.get('mapped') is not True:
                            raise RuntimeError('Verified VST libraries were not mapped in test OBS: '+json.dumps(mapped,ensure_ascii=False))
                        browser_result['verified_vst_mapped']=True
                    if args.browser_vst_dialog:
                        cleanup=subprocess.run(command,env=env,input=json.dumps({'port':port,'password':password,'fixture_operation':'remove'})+'\n',
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=20,check=True)
                        if password in cleanup.stdout or password in cleanup.stderr or json.loads(cleanup.stdout).get('ok') is not True:
                            raise RuntimeError('VST fixture cleanup failed.')
                        browser_result['temporary_input_removed'] = True
                finally:
                    relay.shutdown()
                    thread.join(timeout=5)
            (shared/'done.json').write_text(json.dumps({'ok':ok}))
            stdout,stderr=obs.communicate(timeout=25)
            if obs.returncode or not ok:raise RuntimeError('Flatpak OBS direct snapshot failed.')
            observation=json.loads(stdout)
            if (not observation['pass'] or not observation['obs_smoke']['direct_test']['client_finished']
                    or observation['obs_smoke']['relay_socket_removed'] is not True
                    or observation['obs_smoke']['obs_exit_code']!=0):
                raise RuntimeError('OBS isolation or cleanup did not pass.')
            print(json.dumps({'ok':True,'bundle_sha256':args.bundle_sha256,'negative_control_pass':True,
                              'client':result,'browser':browser_result,'obs':observation},indent=2))
        finally:
            if obs.poll() is None:
                obs.send_signal(signal.SIGINT)
                try:obs.wait(timeout=10)
                except subprocess.TimeoutExpired:obs.kill();obs.wait(timeout=5)
            if obs.stdout:obs.stdout.close()
            if obs.stderr:obs.stderr.close()


if __name__=='__main__':
    sys.exit(main())
