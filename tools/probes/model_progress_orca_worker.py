"""Inner Orca model-progress test; only inside the isolated launcher."""
import json, os, selectors, socket, subprocess, sys, time, tempfile
from datetime import datetime
from pathlib import Path
if len(sys.argv) not in (3,4) or sys.argv[1] != '--isolated-worker' or (len(sys.argv)==4 and sys.argv[3]!='--music'): raise SystemExit('Use the isolated launcher.')
music = len(sys.argv)==4
home = Path('/work/home')
if Path('/home/jolanda').exists() or Path('/dev/snd').exists() or os.environ.get('HOME') != str(home): raise SystemExit('Unsafe isolation.')
with socket.socket() as probe:
    probe.settimeout(.5)
    if probe.connect_ex(('127.0.0.1', int(sys.argv[2]))) == 0: raise SystemExit('Host network accessible.')
Path('/tmp/.X11-unix').mkdir(mode=0o1777, exist_ok=True)
Path('/run/user/0').mkdir(mode=0o700, parents=True, exist_ok=True)
env = {**os.environ, 'DISPLAY':':97', 'XDG_RUNTIME_DIR':'/run/user/0', 'XDG_CONFIG_HOME':str(home/'.config'),
       'XDG_CACHE_HOME':str(home/'.cache'), 'XDG_DATA_HOME':str(home/'.local/share'), 'NO_AT_BRIDGE':'0',
       'GTK_MODULES':'gail:atk-bridge', 'LIBGL_ALWAYS_SOFTWARE':'1', 'PULSE_SERVER':'unix:/work/no-pulse',
       'SPEECHD_CMD':'/work/no-speech-dispatcher', 'NODE_PATH':'/work/node_modules', 'NEWSRS_A11Y_ISOLATED':'1'}
x = orca = server = None
try:
    x = subprocess.Popen(['/usr/bin/Xvfb', ':97', '-screen', '0', '1024x768x24', '-nolisten', 'tcp', '-noreset'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    for _ in range(100):
        if Path('/tmp/.X11-unix/X97').exists(): break
        if x.poll() is not None: raise RuntimeError('Private X server stopped: ' + x.stderr.read()[-500:])
        time.sleep(.05)
    else: raise RuntimeError('No private X server')
    log = home/'orca.log'
    with (home/'orca.stderr').open('w+') as error_log:
        orca = subprocess.Popen(['/usr/bin/orca', '--debug-file', str(log)], env=env, stdout=subprocess.DEVNULL, stderr=error_log, text=True)
        time.sleep(3)
        if orca.poll() is not None: raise RuntimeError('Orca did not start')
        directory = tempfile.mkdtemp(prefix='newsrs-yue-progress-' if music else 'newsrs-model-orca-')
        fixture = 'visual_text_layers_server.py' if music else 'model_partial_recovery_server.py'
        server = subprocess.Popen(['/work/project/.venv/bin/python', '/work/project/tools/probes/'+fixture, '--disposable-test-data', directory], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        with selectors.DefaultSelector() as selector:
            selector.register(server.stdout, selectors.EVENT_READ)
            if not selector.select(60): raise RuntimeError('Test server timed out')
            origin = server.stdout.readline().strip()
        browser = 'music_progress_orca_browser.cjs' if music else 'model_progress_orca_browser.cjs'
        result = subprocess.run(['/usr/bin/node', '/work/project/tools/probes/'+browser, origin], env=env, capture_output=True, text=True, timeout=90)
        if result.returncode: raise RuntimeError('Browser test failed: ' + result.stderr[-1500:])
        time.sleep(1)
        if orca.poll() is not None: raise RuntimeError('Orca stopped unexpectedly')
        orca.terminate()
        try: orca.wait(timeout=10)
        except subprocess.TimeoutExpired: orca.kill(); orca.wait()
    result = json.loads(result.stdout.splitlines()[-1])
    lines = [line.strip() for line in log.read_text(errors='replace').splitlines() if 'SPEECH OUTPUT:' in line]
    def seconds(value): return value.hour*3600 + value.minute*60 + value.second + value.microsecond/1e6
    def in_window(line, window):
        try: stamp = seconds(datetime.strptime(line[:15], '%H:%M:%S.%f'))
        except ValueError: return False
        start, end = [seconds(datetime.fromtimestamp(value/1000)) for value in window]
        return (stamp-start)%86400 <= (end-start)%86400
    if music:
        growth = [line for line in lines if in_window(line, result['growth_window'])]
        checks = {'initial_step_read':any('32 z 64' in line and in_window(line,result['initial_focus']) for line in lines),
                  'updated_step_read':any('48 z 64' in line and in_window(line,result['updated_focus']) for line in lines),
                  'no_progress_tick_speech':not any('48 z 64' in line or '75 percent' in line for line in growth),
                  'phase_announced':any('Druhá skladba' in line and 'generování hudby' in line and in_window(line,result['phase_window']) for line in lines),
                  'simultaneous_first_announced':any('Zkušební skladba' in line and 'Rozpracováno' in line and in_window(line,result['phase_window']) for line in lines),
                  'completion_announced':any('Zkušební skladba' in line and 'Dokončeno' in line and in_window(line,result['done_window']) for line in lines)}
        print(json.dumps({'ok':all(checks.values()),'checks':checks,'growth_speech':growth,'phase_speech':[line for line in lines if in_window(line,result['phase_window'])], 'private_profile':True,'private_network':True},ensure_ascii=False))
        if not all(checks.values()): raise RuntimeError('Music Orca checks failed')
        raise SystemExit(0)
    growth_speech = [line for line in lines if in_window(line, result['growth_window'])]
    automatic = {'download':any('Stahuji' in line and in_window(line, result['download_window']) for line in lines),
                 'verification':any('Ověřuji soubor' in line and in_window(line, result['verify_window']) for line in lines)}
    focus_phrases = {'download':[line for line in lines if 'Stahuji' in line and in_window(line, result['download_focus_window'])],
                     'verification':[line for line in lines if 'Ověřuji soubor' in line and in_window(line, result['verify_focus_window'])]}
    checks = {'download_read_on_focus':any('Stahuji' in line for line in lines),
              'verification_read_on_focus':any('Ověřuji soubor' in line for line in lines),
              'progress_read_on_focus':any('16 B z 24 B' in line for line in lines),
              'no_progress_tick_speech':not any(any(value in line for value in ('8 B', '12 B', '16 B', '33 percent', '50 percent', '66 percent')) for line in growth_speech),
              'focus_phase_not_duplicated':all(len(items)==1 and items[0].count(phrase)==1 for items,phrase in
                  ((focus_phrases['download'],'Stahuji'),(focus_phrases['verification'],'Ověřuji soubor')))}
    candidate_speech={role:any(('Testovací fáze '+role) in line and in_window(line, window) for line in lines)
                      for role, window in result['candidates'].items()}
    print(json.dumps({'ok': all(checks.values()), 'checks': checks, 'automatic_phase_speech':automatic, 'candidate_speech':candidate_speech, 'growth_speech': growth_speech,
                      'relevant_speech':[line for line in lines if 'Stahuji' in line or 'Ověřuji soubor' in line],
                      'speech_tail':lines[-20:], 'private_profile':True, 'private_network':True}, ensure_ascii=False))
    if not all(checks.values()): raise RuntimeError('Orca speech checks failed')
finally:
    for process in (server, orca, x):
        if process is not None and process.poll() is None:
            process.terminate()
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired: process.kill(); process.wait()
