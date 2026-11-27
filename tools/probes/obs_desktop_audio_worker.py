"""Private OBS/desktop audio worker; called only by the namespace launcher."""
import base64
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

extra_args = sys.argv[2:]
web_player = len(extra_args) in (1, 3) and extra_args[0] == '--web-player'
if web_player and len(extra_args) == 3 and extra_args[1] == '--sample-ms' and extra_args[2].isdigit():
    sample_ms = int(extra_args[2])
elif web_player and len(extra_args) == 1:
    sample_ms = 3000
else:
    sample_ms = 3000 if not extra_args else 0
if not 3000 <= sample_ms <= 10000 or os.environ.get('HOME') != '/work/home' or Path('/home/jolanda').exists() or Path('/dev/snd').exists():
    raise SystemExit('Unsafe isolation')
with socket.socket() as probe:
    probe.settimeout(.5)
    if probe.connect_ex(('127.0.0.1', int(sys.argv[1]))) == 0: raise SystemExit('Host network accessible')
sys.path.insert(0, '/work/project/tools/probes')
from obs_websocket_probe import receive, send, read_exact

home = Path('/work/home'); runtime = Path('/run/user/0'); runtime.mkdir(mode=0o700, parents=True)
Path('/tmp/.X11-unix').mkdir(mode=0o1777, exist_ok=True)
config_dir = home/'.config/obs-studio/plugin_config/obs-websocket'; config_dir.mkdir(parents=True)
with socket.socket() as probe:
    probe.bind(('127.0.0.1',0)); port = probe.getsockname()[1]
password = secrets.token_urlsafe(32)
(config_dir/'config.json').write_text(json.dumps({'first_load':False,'server_enabled':True,'server_port':port,
                                                  'auth_required':True,'server_password':password,'alerts_enabled':False}))
(home/'.config/obs-studio/user.ini').write_text('[General]\nFirstRun=true\n')
profile = home/'.config/obs-studio/basic/profiles/Untitled'; profile.mkdir(parents=True)
(profile/'basic.ini').write_text('[General]\nName=Untitled\n[Output]\nMode=Simple\n[SimpleOutput]\nFilePath=/work/output\nRecQuality=Small\nRecEncoder=x264\nRecAudioEncoder=aac\nRecTracks=1\nRecFormat2=mkv\n')
env = dict(os.environ, DISPLAY=':97', XDG_RUNTIME_DIR=str(runtime), XDG_CONFIG_HOME=str(home/'.config'),
           XDG_CACHE_HOME=str(home/'.cache'), XDG_DATA_HOME=str(home/'.local/share'), QT_QPA_PLATFORM='xcb',
           XDG_SESSION_TYPE='x11', ALSA_CONFIG_PATH='/dev/null', PULSE_SERVER=f'unix:{runtime}/pulse/native',
           NEWSRS_TEST_WEB_ROOT='/work/package/usr/share/newsrs-desktop/web',
           NEWSRS_TEST_BACKEND_ROOT='/work/package/usr/lib/newsrs-desktop/python', NEWSRS_TEST_AUDIO_FORMAT='flac',
           NEWSRS_TEST_EXTRA_ENTRIES='29' if web_player else '0')
# This worker itself runs in the restricted bubblewrap namespace, without host
# network or physical audio. WebKit's nested sandbox cannot create another
# namespace there; disable only that inner sandbox for this disposable probe.
if not web_player:
    env['WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS'] = '1'
processes=[]; connection=None; obs_log=None; desktop_log=None
try:
    for command in (['/usr/bin/Xvfb',':97','-screen','0','1366x920x24','-nolisten','tcp'],
                    ['/usr/bin/pipewire'],['/usr/bin/wireplumber','-p','policy'],['/usr/bin/pipewire-pulse']):
        processes.append(subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
    for _ in range(200):
        if (runtime/'pulse/native').exists() and Path('/tmp/.X11-unix/X97').exists(): break
        if any(p.poll() is not None for p in processes): raise RuntimeError('Private display or audio service exited')
        time.sleep(.05)
    else: raise RuntimeError('Private display or audio unavailable')
    sys.path.insert(0,'/work/package/usr/lib/newsrs-desktop/python')
    from newsrs.linux_pulse import Connection
    with Connection(runtime/'pulse/native') as pulse:
        sinks = pulse.sinks()
        if 'PipeWire' not in pulse.server()[0] or any(sink.hardware or sink.name != 'auto_null' for sink in sinks):
            raise RuntimeError('Private server unexpectedly exposes another output')
        if not any(sink.name == 'auto_null' for sink in sinks): raise RuntimeError('Private sink missing')
    data = Path('/tmp/newsrs-remaining-obs');data.mkdir(mode=0o700)
    server = subprocess.Popen(['/work/project/.venv/bin/python','/work/project/tools/probes/playlist_load_server.py',
        '--disposable-test-data',str(data)],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    processes.append(server)
    fixture=json.loads(server.stdout.readline()); origin=fixture['url']
    if not web_player:
        desktop_log=open('/work/output/desktop.log','w+')
        window=subprocess.Popen(['/work/package/usr/lib/newsrs-desktop/newsrs-window',origin],env=env,stdin=subprocess.PIPE,
                                stdout=desktop_log,stderr=subprocess.STDOUT);processes.append(window)
        for _ in range(150):
            tree=subprocess.check_output(['/usr/bin/xwininfo','-root','-tree'],env=env,text=True)
            if 'NewsRS 0.1.1' in tree: break
            if window.poll() is not None: raise RuntimeError('Desktop window exited')
            time.sleep(.1)
        else: raise RuntimeError('Desktop window did not open')
    obs_log=open('/work/output/obs.log','w+')
    obs=subprocess.Popen(['/usr/bin/obs','--multi','--disable-updater','--disable-missing-files-check','--only-bundled-plugins'],
                         env=env,stdin=subprocess.DEVNULL,stdout=obs_log,stderr=subprocess.STDOUT);processes.append(obs)
    for _ in range(300):
        if obs.poll() is not None: raise RuntimeError('OBS exited')
        try: connection=socket.create_connection(('127.0.0.1',port),timeout=.2);break
        except OSError: time.sleep(.1)
    else: raise RuntimeError('OBS websocket unavailable')
    connection.settimeout(15)
    key=base64.b64encode(os.urandom(16)).decode()
    connection.sendall((f'GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
    header=b''
    while not header.endswith(b'\r\n\r\n') and len(header)<16384: header+=read_exact(connection,1)
    if not header.startswith(b'HTTP/1.1 101'): raise RuntimeError('OBS websocket handshake failed')
    hello=receive(connection);auth=hello['d']['authentication']
    secret=base64.b64encode(hashlib.sha256((password+auth['salt']).encode()).digest()).decode()
    token=base64.b64encode(hashlib.sha256((secret+auth['challenge']).encode()).digest()).decode()
    send(connection,{'op':1,'d':{'rpcVersion':1,'authentication':token,'eventSubscriptions':0}})
    if receive(connection).get('op')!=2: raise RuntimeError('OBS authentication failed')
    def call(name, data=None):
        send(connection,{'op':6,'d':{'requestType':name,'requestId':name,'requestData':data or {}}})
        reply=receive(connection)
        while reply.get('op')==5: reply=receive(connection)
        if reply.get('op')!=7 or reply['d']['requestId']!=name or not reply['d']['requestStatus']['result']:
            raise RuntimeError(f'OBS {name} failed: {reply}')
        return reply['d'].get('responseData',{})
    for _ in range(100):
        try:
            streaming = call('GetStreamStatus')['outputActive']
            break
        except RuntimeError as error:
            if "'code': 207" not in str(error): raise
            time.sleep(.1)
    else: raise RuntimeError('OBS was not ready')
    if streaming: raise RuntimeError('Unexpected streaming')
    kinds=call('GetInputKindList')['inputKinds']
    if 'pulse_output_capture' not in kinds: raise RuntimeError('OBS PulseAudio output capture unavailable')
    scene=call('GetCurrentProgramScene')['currentProgramSceneName']
    call('CreateInput',{'sceneName':scene,'inputName':'Synthetic desktop monitor',
                        'inputKind':'pulse_output_capture','inputSettings':{'device_id':'auto_null.monitor'}})
    call('SetCurrentProgramScene',{'sceneName':scene})
    call('SetVideoSettings',{'baseWidth':640,'baseHeight':360,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
    for category,name,value in (('Output','Mode','Simple'),('SimpleOutput','RecQuality','Small'),
                                ('SimpleOutput','RecEncoder','x264'),('SimpleOutput','RecFormat2','mkv')):
        call('SetProfileParameter',{'parameterCategory':category,'parameterName':name,'parameterValue':value})
    call('SetRecordDirectory',{'recordDirectory':'/work/output'})
    call('StartRecord')
    for _ in range(100):
        if call('GetRecordStatus')['outputActive']:
            recording_start=time.monotonic(); break
        if obs.poll() is not None: raise RuntimeError('OBS exited while starting recording')
        time.sleep(.1)
    else:
        from PIL import ImageGrab
        ImageGrab.grab(xdisplay=':97').save('/work/output/failure.png')
        raise RuntimeError('OBS did not start recording')
    time.sleep(1)
    if web_player:
        browser=subprocess.run(['/usr/bin/node','/work/project/tools/probes/obs_player_browser.cjs',origin,str(sample_ms)],
                               env=dict(env,NEWSRS_OBS_ISOLATED='1'),stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=sample_ms/500+30)
        if browser.returncode: raise RuntimeError('Web player failed: '+browser.stderr[-1200:])
        browser_result=json.loads(browser.stdout.strip().splitlines()[-1])
        if not browser_result.get('ok'): raise RuntimeError('Web player not confirmed')
    else:
        browser_result=None
    x=c.CDLL('libX11.so.6');t=c.CDLL('libXtst.so.6');x.XOpenDisplay.restype=c.c_void_p
    x.XFlush.argtypes=[c.c_void_p];t.XTestFakeMotionEvent.argtypes=[c.c_void_p,c.c_int,c.c_int,c.c_int,c.c_ulong]
    t.XTestFakeButtonEvent.argtypes=[c.c_void_p,c.c_uint,c.c_int,c.c_ulong]
    display=x.XOpenDisplay(b':97')
    if not display: raise RuntimeError('Private X connection failed')
    # The desktop window is 1280x850; place it on top and activate its lower play button.
    # OBS is behind it, because it was launched later; focus the known window first.
    if not web_player:
        tree=subprocess.check_output(['/usr/bin/xwininfo','-root','-tree'],env=env,text=True)
        import re
        match=re.search(r'(0x[0-9a-f]+) "NewsRS 0\.1\.1"',tree)
        if not match: raise RuntimeError('Desktop window disappeared')
        x.XRaiseWindow.argtypes=[c.c_void_p,c.c_ulong];x.XSetInputFocus.argtypes=[c.c_void_p,c.c_ulong,c.c_int,c.c_ulong]
        wid=int(match.group(1),16);x.XRaiseWindow(display,wid);x.XSetInputFocus(display,wid,1,0);x.XFlush(display)
        time.sleep(.5)
        t.XTestFakeMotionEvent(display,-1,450,806,0);t.XTestFakeButtonEvent(display,1,1,0);t.XTestFakeButtonEvent(display,1,0,0);x.XFlush(display)
        import sqlite3
        for _ in range(200):
            with sqlite3.connect(data/'newsrs.sqlite3') as database:
                lease=database.execute('SELECT reported_entry_id FROM playlist_playback_lease WHERE id=1').fetchone()
            if lease and lease[0]: break
            time.sleep(.1)
        else: raise RuntimeError('Desktop playback did not start')
        time.sleep(7)
    from PIL import ImageGrab
    ImageGrab.grab(xdisplay=':97').save('/work/output/playback.png')
    if not call('GetRecordStatus')['outputActive'] or call('GetStreamStatus')['outputActive']: raise RuntimeError('Unexpected OBS output state')
    recording_end=time.monotonic()
    stopped=call('StopRecord'); source=Path(stopped['outputPath'])
    if source.parent != Path('/work/output') or not source.is_file(): raise RuntimeError('Unexpected recording path')
    source.rename('/work/output/recording.mkv')
    obs_log.flush(); obs_log.seek(0)
    pulse_lines=[line for line in obs_log.read().splitlines() if 'pulse-input' in line]
    print(json.dumps({'ok':True,'private_network':True,'physical_audio_devices':False,'streaming':False,'pulse_log':pulse_lines,
                      'obs_version':call('GetVersion')['obsVersion'],'source':'packaged web UI in Chromium synthetic FLAC' if web_player else 'packaged desktop synthetic FLAC',
                      'browser':browser_result,'recording_start':recording_start,'recording_end':recording_end,
                      'sink':'private auto_null monitor'}),flush=True)
except Exception:
    try:
        from PIL import ImageGrab
        ImageGrab.grab(xdisplay=':97').save('/work/output/failure.png')
    except Exception:
        pass
    raise
finally:
    if connection: connection.close()
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired: process.kill();process.wait()
    if obs_log:
        obs_log.flush(); obs_log.seek(0)
        print('OBS log tail:\n' + obs_log.read()[-9000:], file=sys.stderr)
        obs_log.close()
    if desktop_log:
        desktop_log.flush(); desktop_log.seek(0)
        print('Desktop log tail:\n' + desktop_log.read()[-5000:], file=sys.stderr)
        desktop_log.close()
