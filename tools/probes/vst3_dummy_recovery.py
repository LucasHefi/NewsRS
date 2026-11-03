#!/usr/bin/env python3
"""JACK dummy VST crash experiment; no OBS or audio-device routing.

Requires separately supplied Carla, JACK dummy and 3BandEQ files. Timing is
exploratory, especially when JACK reports xruns. See the integration evidence.
"""
import array, ctypes as c, json, math, os, random, re, secrets, select, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT=Path(os.environ.get('NEWSRS_TEST_ROOT', '/nonexistent'))
PLUGINS = {
    'dpf-vst3-eq': {'type': 'vst3', 'path': 'lib/vst3/3BandEQ.vst3', 'label': '3 Band EQ', 'unique_id': -829444581, 'name': '3 Band EQ'},
    'lsp-vst2-compressor': {'type': 'vst2', 'path': 'lib/vst/lsp-plugins.vst/compressor-stereo.so',
                            'label': 'LSP Compressor Stereo [VST]', 'unique_id': 1970172771, 'name': 'Compressor Stereo'},
    'lsp-vst3-compressor': {'type': 'vst3', 'path': 'lib/vst3/lsp-plugins.vst3',
                            'label': 'Compressor Stereo', 'unique_id': 1402510915, 'name': 'Compressor Stereo'},
    'sdk-vst3-compressor': {'type': 'vst3', 'path': 'lib/vst3/lsp-plugins.vst3',
                            'label': 'Compressor Stereo', 'unique_id': 0, 'name': 'NewsRS_SDK_VST'},
}


def selected_plugin():
    name = os.environ.get('NEWSRS_TEST_PLUGIN', 'dpf-vst3-eq')
    if name not in PLUGINS: raise RuntimeError('Unsupported test plugin')
    return name, PLUGINS[name]

def require_virtual_display():
    # xvfb-run can continue even if Xvfb has crashed. Fail before loading a
    # plugin unless the freshly started virtual display actually accepts X11.
    x11=c.CDLL('libX11.so.6');x11.XOpenDisplay.argtypes=[c.c_char_p];x11.XOpenDisplay.restype=c.c_void_p
    x11.XCloseDisplay.argtypes=[c.c_void_p]
    display=x11.XOpenDisplay(None)
    if not display:raise RuntimeError('Test virtual display is unavailable')
    x11.XCloseDisplay(display)


def host():
    require_virtual_display()
    sys.path.insert(0,str(ROOT/'share/carla'))
    from carla_backend import CarlaHostDLL,BINARY_POSIX64,PLUGIN_VST2,PLUGIN_VST3,ENGINE_OPTION_PATH_BINARIES,ENGINE_OPTION_PATH_RESOURCES
    _, plugin=selected_plugin()
    h=CarlaHostDLL(str(ROOT/'lib/carla/libcarla_standalone2.so'),False)
    h.set_engine_option(ENGINE_OPTION_PATH_BINARIES,0,str(ROOT/'lib/carla'))
    h.set_engine_option(ENGINE_OPTION_PATH_RESOURCES,0,str(ROOT/'share/carla/resources'))
    if not h.engine_init('JACK','NewsRS_VST_host'):raise RuntimeError(h.get_last_error())
    plugin_type = PLUGIN_VST2 if plugin['type']=='vst2' else PLUGIN_VST3
    if not h.add_plugin(BINARY_POSIX64,plugin_type,str(ROOT/plugin['path']),None,plugin['label'],plugin['unique_id'],None,0):raise RuntimeError(h.get_last_error())
    info=h.get_plugin_info(0)
    if info['name'] != plugin['name'] or info['type'] != plugin_type or info['uniqueId'] != plugin['unique_id']:
        print('ERROR plugin_mismatch',flush=True)
        raise RuntimeError('Unexpected plugin')
    h.set_active(0,True)
    print(f'READY {os.getpid()}',flush=True)
    while True:
        h.engine_idle();time.sleep(.05)

def watch_exit(pidfd, on_exit, stop):
    """Observe one pinned process identity until it exits or polling is stopped."""
    while not stop.is_set():
        if select.select([pidfd], [], [], .05)[0]:
            if not stop.is_set():
                on_exit()
            return


def watch_heartbeat(fd, pidfd, on_failure, stop, ready, timeout_seconds=.25):
    """Test-only watchdog: a live process must complete blocks periodically."""
    last = None
    while not stop.is_set():
        readable = select.select([fd, pidfd], [], [], .02)[0]
        if pidfd in readable:
            if not stop.is_set(): on_failure('exit')
            return
        if fd in readable:
            try: os.eventfd_read(fd)
            except BlockingIOError: continue
            last = time.monotonic(); ready.set()
        elif last is not None and time.monotonic() - last >= timeout_seconds:
            if not stop.is_set(): on_failure('stalled')
            return

def measure():
    plugin_name, plugin = selected_plugin()
    stall_test = os.environ.get('NEWSRS_TEST_STALL') == '1'
    heartbeat = os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK) if stall_test else None
    child_env = os.environ.copy()
    if heartbeat is not None: child_env['NEWSRS_TEST_HEARTBEAT_FD'] = str(heartbeat)
    command = (['/work/sdkhost', str(ROOT/plugin['path'])] if plugin_name == 'sdk-vst3-compressor'
               else [sys.executable, __file__, 'host'])
    child=subprocess.Popen(['xvfb-run','-a','-s','-screen 0 640x480x24 -nolisten tcp -extension GLX',*command],stdout=subprocess.PIPE,
                           stderr=None if plugin_name == 'sdk-vst3-compressor' else subprocess.DEVNULL,text=True,start_new_session=True,
                           env=child_env, pass_fds=(heartbeat,) if heartbeat is not None else ())
    Path(os.environ['NEWSRS_TEST_HOST_PIDFILE']).write_text(str(child.pid))
    j=c.CDLL('libjack.so.0');j.jack_client_open.restype=c.c_void_p;j.jack_client_open.argtypes=[c.c_char_p,c.c_int,c.POINTER(c.c_int)]
    j.jack_port_register.restype=c.c_void_p;j.jack_port_register.argtypes=[c.c_void_p,c.c_char_p,c.c_char_p,c.c_ulong,c.c_ulong]
    j.jack_port_get_buffer.restype=c.c_void_p;j.jack_port_get_buffer.argtypes=[c.c_void_p,c.c_uint32]
    j.jack_set_process_callback.argtypes=[c.c_void_p,c.c_void_p,c.c_void_p];j.jack_set_xrun_callback.argtypes=[c.c_void_p,c.c_void_p,c.c_void_p]
    j.jack_get_sample_rate.argtypes=[c.c_void_p];j.jack_get_sample_rate.restype=c.c_uint32
    j.jack_get_buffer_size.argtypes=[c.c_void_p];j.jack_get_buffer_size.restype=c.c_uint32
    j.jack_get_cycle_times.argtypes=[c.c_void_p,c.POINTER(c.c_uint32),c.POINTER(c.c_uint64),c.POINTER(c.c_uint64),c.POINTER(c.c_float)]
    j.jack_get_cycle_times.restype=c.c_int
    j.jack_activate.argtypes=[c.c_void_p];j.jack_connect.argtypes=[c.c_void_p,c.c_char_p,c.c_char_p];j.jack_disconnect.argtypes=[c.c_void_p,c.c_char_p,c.c_char_p];j.jack_client_close.argtypes=[c.c_void_p]
    client=None; pidfd=None; monitor=None; stop_monitor=threading.Event()
    try:
        import selectors
        with selectors.DefaultSelector() as sel:
            sel.register(child.stdout,selectors.EVENT_READ)
            if not sel.select(20):raise RuntimeError('host did not start')
            ready=child.stdout.readline().strip()
            if ready == 'ERROR plugin_mismatch':raise RuntimeError('test host selected a different plugin')
            if not re.fullmatch(r'READY [1-9][0-9]*',ready):raise RuntimeError('host did not start')
            host_pid=int(ready.split()[1])
        status=c.c_int();client=j.jack_client_open(b'NewsRS_signal',1,c.byref(status))
        if not client:raise RuntimeError('cannot connect test JACK')
        if j.jack_get_sample_rate(client)!=48000 or j.jack_get_buffer_size(client)!=512:raise RuntimeError('unexpected JACK configuration')
        typ=b'32 bit float mono audio'
        preconnected=os.environ.get('NEWSRS_TEST_PRECONNECTED')=='1'
        automatic=os.environ.get('NEWSRS_TEST_AUTO_DRY')=='1'
        port_specs=[(b'out_1',2),(b'out_2',2),(b'in_1',1),(b'in_2',1)]
        if preconnected:port_specs.extend([(b'dry_1',1),(b'dry_2',1),(b'mix_out_1',2),(b'mix_out_2',2),(b'mix_in_1',1),(b'mix_in_2',1)])
        ports=[j.jack_port_register(client,n,typ,f,0) for n,f in port_specs]
        if not all(ports):raise RuntimeError('port registration failed')
        rng=random.Random(31337);samples=array.array('f',[.2 if rng.getrandbits(1) else -.2 for _ in range(262144)])
        base=samples.buffer_info()[0]; captured=[array.array('f'),array.array('f')];dry_captured=[array.array('f'),array.array('f')];mix_captured=[array.array('f'),array.array('f')];cycles=[];state={'frames':0,'xruns':0,'buffer_error':False,'timing_error':False,'use_dry':False,'detected_ns':None,'switch_applied_frame':None,'failure_reason':None}
        CB=c.CFUNCTYPE(c.c_int,c.c_uint32,c.c_void_p);XC=c.CFUNCTYPE(c.c_int,c.c_void_p)
        @CB
        def callback(n,_):
            frame=state['frames']
            jack_frame=c.c_uint32(); cycle_start=c.c_uint64(); cycle_next=c.c_uint64(); period=c.c_float()
            if j.jack_get_cycle_times(client,c.byref(jack_frame),c.byref(cycle_start),c.byref(cycle_next),c.byref(period)):
                state['timing_error']=True; return 1
            cycles.append((frame,jack_frame.value,cycle_start.value,cycle_next.value,state['xruns'],time.monotonic_ns()))
            if frame+n > len(samples):state['buffer_error']=True;return 1
            out=[j.jack_port_get_buffer(p,n) for p in ports]
            c.memmove(out[0],base+frame*4,n*4);c.memmove(out[1],base+frame*4,n*4)
            for k in range(2):captured[k].frombytes(c.string_at(out[k+2],n*4))
            if preconnected:
                if state['use_dry'] and state['switch_applied_frame'] is None:state['switch_applied_frame']=frame
                for k in range(2):
                    dry_captured[k].frombytes(c.string_at(out[k+4],n*4))
                    c.memmove(out[k+6],out[k+(4 if state['use_dry'] else 2)],n*4)
                    mix_captured[k].frombytes(c.string_at(out[k+8],n*4))
            state['frames']+=n
            return 0
        @XC
        def xrun(_):state['xruns']+=1;return 0
        if j.jack_set_process_callback(client,c.cast(callback,c.c_void_p),None) or j.jack_set_xrun_callback(client,c.cast(xrun,c.c_void_p),None) or j.jack_activate(client):raise RuntimeError('activation failed')
        plugin_name, plugin=selected_plugin()
        wet_name=plugin['name'].encode('ascii')
        wet_routes=[(b'NewsRS_signal:out_1',wet_name+b':input_1'),(b'NewsRS_signal:out_2',wet_name+b':input_2'),(wet_name+b':output_1',b'NewsRS_signal:in_1'),(wet_name+b':output_2',b'NewsRS_signal:in_2')]
        for a,b in wet_routes:
            if j.jack_connect(client,a,b):raise RuntimeError(f'wet routing failed {a} {b}')
        if preconnected:
            for a,b in [(b'NewsRS_signal:out_1',b'NewsRS_signal:dry_1'),(b'NewsRS_signal:out_2',b'NewsRS_signal:dry_2'),
                        (b'NewsRS_signal:mix_out_1',b'NewsRS_signal:mix_in_1'),(b'NewsRS_signal:mix_out_2',b'NewsRS_signal:mix_in_2')]:
                if j.jack_connect(client,a,b):raise RuntimeError('preconnected dry routing failed')
        if automatic:
            if not hasattr(os,'pidfd_open') or not hasattr(signal,'pidfd_send_signal'):raise RuntimeError('pidfd support required')
            if os.getpgid(host_pid)!=child.pid:raise RuntimeError('unexpected host process group')
            pidfd=os.pidfd_open(host_pid)
            if os.getpgid(host_pid)!=child.pid:raise RuntimeError('host process group changed')
            def detected(reason='exit'):
                state['detected_ns']=time.monotonic_ns();state['use_dry']=True
                state['failure_reason']=reason
                if reason == 'stalled':
                    try: signal.pidfd_send_signal(pidfd,signal.SIGKILL)
                    except ProcessLookupError: pass
            ready_heartbeat=threading.Event()
            monitor=(threading.Thread(target=watch_heartbeat,args=(heartbeat,pidfd,detected,stop_monitor,ready_heartbeat),daemon=True)
                     if stall_test else threading.Thread(target=watch_exit,args=(pidfd,detected,stop_monitor),daemon=True))
            monitor.start()
            if stall_test and not ready_heartbeat.wait(3): raise RuntimeError('host heartbeat unavailable')
        time.sleep(1.0)
        if stall_test and state['detected_ns'] is not None: raise RuntimeError('watchdog activated before the test stall')
        live_control=os.environ.get('NEWSRS_TEST_LIVE_CONTROL')=='1'
        if live_control:
            for a,b in wet_routes:
                if j.jack_disconnect(client,a,b):raise RuntimeError('control disconnect failed')
            time.sleep(.1)
        before=state['frames'];start=time.monotonic();start_ns=time.monotonic_ns()
        if not live_control:
            if automatic:
                signal.pidfd_send_signal(pidfd,signal.SIGSTOP if stall_test else signal.SIGKILL)
                monitor.join(timeout=5)
                if monitor.is_alive() or state['detected_ns'] is None:raise RuntimeError('host exit not detected')
                if stall_test and state['failure_reason'] != 'stalled':raise RuntimeError('stall was not detected')
            else:
                os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=5)
        stopped=time.monotonic()
        delay_ms=int(os.environ.get('NEWSRS_TEST_BYPASS_DELAY_MS','0'))
        if not 0 <= delay_ms <= 300: raise RuntimeError('bad test delay')
        time.sleep(delay_ms/1000)
        delay_end=time.monotonic(); connect_ms=[]; switch_frame=None
        if preconnected and not automatic:
            # A deliberate control signal, not automatic crash detection.
            switch_frame=state['frames'];state['use_dry']=True
        if not preconnected:
            for a,b in [(b'NewsRS_signal:out_1',b'NewsRS_signal:in_1'),(b'NewsRS_signal:out_2',b'NewsRS_signal:in_2')]:
                connect_start=time.monotonic()
                if j.jack_connect(client,a,b):raise RuntimeError('dry routing failed')
                connect_ms.append(round(1000*(time.monotonic()-connect_start),2))
        control_ms=1000*(time.monotonic()-start);after=state['frames']
        time.sleep(1.0);end=state['frames']
        j.jack_client_close(client);client=None
        if automatic and state['switch_applied_frame'] is None:raise RuntimeError('automatic switch was not applied')
        if state['buffer_error'] or state['timing_error'] or end<before+24000:raise RuntimeError('incomplete capture')
        # JACK timestamps may advance past skipped cycles after an xrun.
        analysis_end=after+(48000 if preconnected else 12000)
        relevant=[x for x in cycles if before-4096 <= x[0] <= analysis_end]
        gaps=[{'captured_frame':b[0], 'jack_frame_delta':(b[1]-a[1]) & 0xffffffff,
               'cycle_time_gap_us':int(b[2])-int(a[3]),'xruns_seen':b[4]}
              for a,b in zip(relevant,relevant[1:]) if ((b[1]-a[1]) & 0xffffffff)!=512 or b[2]>a[3]+1000]
        wall_gaps=[round((b[5]-a[5])/1e6,3) for a,b in zip(relevant,relevant[1:])]
        result={'plugin':plugin_name,'sample_rate_hz':48000,'period_frames':512,'captured_frames':end,'kill_frame':None if live_control or stall_test else before,'suspend_frame':before if stall_test else None,'event_frame':before,'reconnected_frame':None if preconnected else after,'switch_frame':state['switch_applied_frame'] if automatic else switch_frame,'observation_frame':after,'control_reconnect_ms':None if preconnected else round(control_ms,2),'xruns':state['xruns'],'host_exit':child.poll(),'live_host_control':live_control,'preconnected_dry_observed':preconnected,'automatic_host_exit_detection':automatic and not stall_test,'automatic_stall_detection':stall_test,'failure_reason':state['failure_reason'],'heartbeat_timeout_ms':250 if stall_test else None,'detection_ms':round((state['detected_ns']-start_ns)/1e6,3) if state['detected_ns'] is not None else None,'intentional_delay_ms':delay_ms,'stop_wait_ms':round(1000*(stopped-start),2),'actual_delay_ms':round(1000*(delay_end-stopped),2),'connect_calls_ms':connect_ms,'cycle_discontinuities':gaps,'max_callback_interval_ms':max(wall_gaps,default=None),'channels':[]}
        for data in (mix_captured if preconnected else captured):
            finite=all(math.isfinite(x) for x in data)
            best=(0,0);run=None
            for i in range(max(0,before-512),min(len(data),analysis_end)):
                if abs(data[i])<1e-7:
                    if run is None:run=i
                    if i-run+1>best[1]:best=(run,i-run+1)
                else:run=None
            # PRBS makes a 32-sample exact match an unambiguous local alignment.
            index=min(len(data)-1000,after+12000)
            if index<0:raise RuntimeError('not enough dry audio')
            lags=[]
            for lag in range(0,min(index,4096)):
                if all(abs(data[index+k]-samples[index+k-lag])<1e-6 for k in range(32)):
                    lags.append(lag)
            lag=lags[0] if len(lags)==1 else None
            pre_index=max(4096,before-12000)
            pre_lags=[d for d in range(0,min(pre_index,4096)) if all(abs(data[pre_index+k]-samples[pre_index+k-d])<1e-6 for k in range(32))]
            pre_lag=pre_lags[0] if len(pre_lags)==1 else None
            valid_lags=[d for d in {pre_lag,lag} if d is not None]
            bad=[]
            for block in range(max(4096,before-4096),min(len(data)-512,analysis_end),512):
                errors_for_lags=[sum(abs(data[block+k]-samples[block+k-d]) for k in range(512))/512 for d in valid_lags]
                if not errors_for_lags or min(errors_for_lags)>1e-6: bad.append(block)
            max_bad=0; current=0; last=None
            for block in bad:
                current=current+1 if last is not None and block-last==512 else 1
                max_bad=max(max_bad,current); last=block
            errors=[abs(data[i]-samples[i-lag]) for i in range(index,min(index+4000,len(data)))] if lag is not None else []
            channel={'finite':finite,'zero_run_start':best[0] if best[1] else None,'zero_run_frames':best[1], 'zero_run_ms':round(best[1]/48,2),'pre_matching_lag_frames' if preconnected else 'wet_matching_lag_frames':pre_lag,'dry_matching_lag_frames':lag,'bad_512_frame_blocks':len(bad),'longest_bad_block_run':max_bad,'dry_max_abs_error':max(errors) if errors else None,'pre_event_rms' if preconnected else 'wet_rms':round(math.sqrt(sum(v*v for v in data[max(0,before-16000):before-1000])/15000),6)}
            result['channels'].append(channel)
        if preconnected:
            result['dry_reference']=[]
            for data in dry_captured:
                index=min(len(data)-1000,after+12000)
                lags=[d for d in range(0,min(index,4096)) if all(abs(data[index+k]-samples[index+k-d])<1e-6 for k in range(32))]
                lag=lags[0] if len(lags)==1 else None
                start=max(4096,before-4096);stop=min(len(data),analysis_end)
                errors=[abs(data[i]-samples[i-lag]) for i in range(start,stop)] if lag is not None else []
                result['dry_reference'].append({'matching_lag_frames':lag,'frames_checked':len(errors),'max_abs_error':max(errors) if errors else None,
                                                'nonfinite_samples':sum(not math.isfinite(x) for x in data[start:stop])})
        print(json.dumps(result),flush=True)
        if any(not x['finite'] or x['dry_matching_lag_frames'] is None or x['dry_max_abs_error']>1e-6 for x in result['channels']):raise RuntimeError('recovery signal differs from original')
        if preconnected and any(x['matching_lag_frames'] is None or x['nonfinite_samples'] or x['max_abs_error']>1e-6 for x in result['dry_reference']):
            raise RuntimeError('preconnected branch differs from original')
    finally:
        stop_monitor.set()
        if monitor:monitor.join(timeout=2)
        if pidfd is not None:os.close(pidfd)
        if heartbeat is not None:os.close(heartbeat)
        if client:j.jack_client_close(client)
        if child.poll() is None:
            os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=5)
        Path(os.environ['NEWSRS_TEST_HOST_PIDFILE']).unlink(missing_ok=True)

def main():
    import argparse
    parser=argparse.ArgumentParser(description='Run a fixed VST recovery experiment using only JACK dummy.')
    parser.add_argument('--root', required=True, type=Path, help='Extracted dependency root ending in usr')
    parser.add_argument('--plugin', choices=sorted(PLUGINS), default='dpf-vst3-eq')
    parser.add_argument('--delay-ms', type=int, default=0, choices=range(301), metavar='0..300')
    parser.add_argument('--jack-timeout-ms', type=int, default=500, choices=range(100, 2001), metavar='100..2000',
                        help='Timeout for the disposable JACK server; not a production recommendation')
    parser.add_argument('--control-live-host', action='store_true', help='Control only: disconnect wet paths but keep the test VST host running')
    parser.add_argument('--preconnected-dry', action='store_true', help='Test a manual switch to a preconnected dry branch, not automatic recovery')
    parser.add_argument('--auto-dry', action='store_true', help='Observe host exit and automatically switch the experimental preconnected branch')
    parser.add_argument('--test-stall', action='store_true', help='Suspend the SDK test host and observe block-heartbeat failure')
    args=parser.parse_args()
    if args.preconnected_dry and args.control_live_host:parser.error('Preconnected observation requires the crash experiment')
    if args.auto_dry and (not args.preconnected_dry or args.delay_ms or args.control_live_host):parser.error('Automatic observation requires --preconnected-dry, zero delay and no live control')
    if args.test_stall and (not args.auto_dry or args.plugin != 'sdk-vst3-compressor' or not hasattr(os, 'eventfd')):
        parser.error('Stall testing requires the SDK host, automatic dry switching and Linux eventfd.')
    if os.environ.get('NEWSRS_VST_ISOLATED') != '1':parser.error('Use vst_isolated_recovery.py to start this probe.')
    global ROOT
    ROOT=args.root.resolve(strict=True)
    required=['bin/jackd','lib/x86_64-linux-gnu/jack/jack_dummy.so', PLUGINS[args.plugin]['path']]
    if args.plugin != 'sdk-vst3-compressor':
        required += ['lib/carla/libcarla_standalone2.so','share/carla/carla_backend.py']
    elif not Path('/work/sdkhost').is_file():
        parser.error('Missing isolated SDK test host.')
    if args.plugin=='lsp-vst2-compressor': required.append('lib/vst/lsp-plugins.vst/liblsp-plugins-vst2.so')
    for relative in required:
        if not (ROOT/relative).exists(): parser.error('Missing required dependency: '+relative)
    with tempfile.TemporaryDirectory(prefix='newsrs-jack-') as tmp:
        env=os.environ.copy(); name='newsrs_'+secrets.token_hex(6)
        env.update({'NEWSRS_TEST_ROOT':str(ROOT),'NEWSRS_TEST_PLUGIN':args.plugin,'NEWSRS_TEST_HOST_PIDFILE':f'{tmp}/host.pid','NEWSRS_TEST_BYPASS_DELAY_MS':str(args.delay_ms),'NEWSRS_TEST_LIVE_CONTROL':'1' if args.control_live_host else '0','NEWSRS_TEST_PRECONNECTED':'1' if args.preconnected_dry else '0','NEWSRS_TEST_AUTO_DRY':'1' if args.auto_dry else '0','NEWSRS_TEST_STALL':'1' if args.test_stall else '0',
                    'JACK_DEFAULT_SERVER':name,'JACK_NO_START_SERVER':'1','JACK_DRIVER_DIR':str(ROOT/'lib/x86_64-linux-gnu/jack'),
                    'LD_LIBRARY_PATH':str(ROOT/'lib/x86_64-linux-gnu'), 'PULSE_SERVER':f'unix:{tmp}/no-pulse','ALSA_CONFIG_PATH':'/dev/null',
                    'XDG_CONFIG_HOME':f'{tmp}/config','XDG_DATA_HOME':f'{tmp}/data','XDG_CACHE_HOME':f'{tmp}/cache',
                    'DBUS_SESSION_BUS_ADDRESS':f'unix:path={tmp}/no-bus'})
        env.pop('JACK_PROMISCUOUS_SERVER',None)
        with open(f'{tmp}/jack.log','w+') as log:
            server=subprocess.Popen([str(ROOT/'bin/jackd'),'-r','-n',name,'-t',str(args.jack_timeout_ms),'-d','dummy','-C','0','-P','0','-r','48000','-p','512'],env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            try:
                time.sleep(1)
                if server.poll() is not None:
                    log.flush();log.seek(0)
                    raise RuntimeError('test JACK failed to start:\n'+log.read())
                run=subprocess.run([sys.executable,__file__,'measure'],env=env,capture_output=True,text=True,timeout=30,start_new_session=True)
                print(run.stdout,end='');print(run.stderr,end='',file=sys.stderr)
                if run.returncode:raise RuntimeError(f'measurement exit {run.returncode}')
                log.flush();log.seek(0);text=log.read()
                timeout_lines=[line for line in text.splitlines() if 'timeout' in line.lower()][:10]
                print(json.dumps({'jack_timeout_ms_requested':args.jack_timeout_ms,'jack_log_xruns':text.lower().count('xrun'),
                                  'jack_timeout_lines':timeout_lines}),flush=True)
            finally:
                pidfile=Path(env['NEWSRS_TEST_HOST_PIDFILE'])
                if pidfile.exists():
                    try: os.killpg(int(pidfile.read_text()),signal.SIGKILL)
                    except ProcessLookupError: pass
                if server.poll() is None:
                    os.killpg(server.pid,signal.SIGTERM)
                    try:server.wait(timeout=5)
                    except subprocess.TimeoutExpired:os.killpg(server.pid,signal.SIGKILL);server.wait()
if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1] in {'host','measure'}:
        name=os.environ.get('JACK_DEFAULT_SERVER','')
        if (os.environ.get('NEWSRS_VST_ISOLATED')!='1' or not re.fullmatch(r'newsrs_[0-9a-f]{12}',name) or os.environ.get('JACK_NO_START_SERVER')!='1'
                or not os.environ.get('NEWSRS_TEST_HOST_PIDFILE') or not ROOT.is_absolute() or not ROOT.exists()):
            print('Internal test process requires an isolated named JACK server.',file=sys.stderr)
            sys.exit(2)
        if sys.argv[1]=='host':host()
        else:measure()
    else:main()
