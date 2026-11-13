"""Inner Orca test worker, callable only inside the isolated launcher."""
import json,os,selectors,socket,subprocess,sys,time,tempfile
from pathlib import Path
if len(sys.argv)!=3 or sys.argv[1]!='--isolated-worker':raise SystemExit('Use the isolated launcher.')
home=Path('/work/home')
if Path('/home/jolanda').exists() or Path('/dev/snd').exists() or os.environ.get('HOME')!=str(home):raise SystemExit('Unsafe isolation.')
with socket.socket() as s:
 s.settimeout(.5)
 if s.connect_ex(('127.0.0.1',int(sys.argv[2])))==0:raise SystemExit('Host network accessible.')
Path('/tmp/.X11-unix').mkdir(mode=0o1777,exist_ok=True);Path('/run/user/0').mkdir(mode=0o700,parents=True,exist_ok=True)
env={**os.environ,'DISPLAY':':97','XDG_RUNTIME_DIR':'/run/user/0','XDG_CONFIG_HOME':str(home/'.config'),'XDG_CACHE_HOME':str(home/'.cache'),'XDG_DATA_HOME':str(home/'.local/share'),'NO_AT_BRIDGE':'0','GTK_MODULES':'gail:atk-bridge','LIBGL_ALWAYS_SOFTWARE':'1','PULSE_SERVER':'unix:/work/no-pulse','SPEECHD_CMD':'/work/no-speech-dispatcher','NODE_PATH':'/work/node_modules','NEWSRS_A11Y_ISOLATED':'1'}
x=orca=server=None
try:
 x=subprocess.Popen(['/usr/bin/Xvfb',':97','-screen','0','1024x768x24','-nolisten','tcp','-noreset'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
 for _ in range(100):
  if Path('/tmp/.X11-unix/X97').exists():break
  if x.poll() is not None:raise RuntimeError('Private X server stopped: '+x.stderr.read()[-500:])
  time.sleep(.05)
 else:raise RuntimeError('No private X server')
 log=home/'orca.log';error_log=(home/'orca.stderr').open('w+')
 orca=subprocess.Popen(['/usr/bin/orca','--debug-file',str(log)],env=env,stdout=subprocess.DEVNULL,stderr=error_log,text=True)
 time.sleep(3)
 if orca.poll() is not None:raise RuntimeError('Orca stopped: '+(home/'orca.stderr').read_text(errors='replace')[-1000:])
 directory=tempfile.mkdtemp(prefix='newsrs-remaining-')
 server=subprocess.Popen(['/work/project/.venv/bin/python','/work/project/tools/probes/playlist_remaining_server.py','--disposable-test-data',directory],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 with selectors.DefaultSelector() as sel:
  sel.register(server.stdout,selectors.EVENT_READ)
  if not sel.select(60):raise RuntimeError('Test server timed out')
  config=json.loads(server.stdout.readline())
 result=subprocess.run(['/usr/bin/node','/work/project/tools/probes/playlist_orca_browser.cjs',config['url']],env=env,capture_output=True,text=True,timeout=90)
 if result.returncode:raise RuntimeError('Browser test failed: '+result.stderr[-1200:])
 time.sleep(1)
 if orca.poll() is not None:raise RuntimeError('Orca stopped: '+(home/'orca.stderr').read_text(errors='replace')[-1000:])
 orca.terminate()
 try:orca.wait(timeout=10)
 except subprocess.TimeoutExpired:orca.kill();orca.wait()
 text=log.read_text(errors='replace') if log.exists() else ''
 lines=[line.strip() for line in text.splitlines() if 'SPEECH OUTPUT:' in line]
 checks={name:any(expected in line for line in lines) for name,expected in [('repeat','Opakovat playlist'),('skip','Při kontrole přeskočit'),('pause','Pozastavit'),('invalid','soubor není dostupný'),('idle_stale','Souhrn vychází ze zastaralé'),('stale','Poslední kontrola playlistu nebo pravidel je zastaralá'),('backend_unavailable','Backend nedostupný'),('backend_recovered','Backend dostupný')]}
 checks['buffering']=any('Přehrávač čeká na zvuková data' in line for line in lines)
 checks['buffer_recovered']=any('Přehrávání pokračuje' in line for line in lines)
 unavailable=next((i for i,line in enumerate(lines) if 'Backend nedostupný' in line),None)
 checks['backend_recovered']=unavailable is not None and any('Backend dostupný' in line for line in lines[unavailable+1:])
 print(json.dumps({'browser':json.loads(result.stdout.splitlines()[-1]),'orca_running':True,'speech_line_count':len(lines),'speech_checks':checks,'speech_sample':lines[-12:],'private_profile':True,'private_network':True},ensure_ascii=False))
 if not all(checks.values()):
  print('\n'.join(text.splitlines()[-60:]),file=sys.stderr)
  raise RuntimeError('Orca did not report all expected controls')
finally:
 for process in (server,orca,x):
  if process is not None and process.poll() is None:
   process.terminate()
   try:process.wait(timeout=5)
   except subprocess.TimeoutExpired:process.kill();process.wait()
