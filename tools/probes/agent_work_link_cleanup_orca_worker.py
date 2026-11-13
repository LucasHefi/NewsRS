"""Inner worker for an isolated Orca and scene-review fixture."""
import json,os,selectors,socket,subprocess,sys,time,tempfile
from pathlib import Path
if len(sys.argv)!=3 or sys.argv[1]!='--isolated-worker':raise SystemExit('Use isolated launcher')
home=Path('/work/home')
if Path('/home/jolanda').exists() or Path('/dev/snd').exists() or os.environ.get('HOME')!=str(home):raise SystemExit('Unsafe isolation')
with socket.socket() as s:
 s.settimeout(.5)
 if s.connect_ex(('127.0.0.1',int(sys.argv[2])))==0:raise SystemExit('Host network accessible')
Path('/tmp/.X11-unix').mkdir(mode=0o1777,exist_ok=True);Path('/run/user/0').mkdir(mode=0o700,parents=True,exist_ok=True)
env={**os.environ,'DISPLAY':':97','XDG_RUNTIME_DIR':'/run/user/0','XDG_CONFIG_HOME':str(home/'.config'),'XDG_CACHE_HOME':str(home/'.cache'),'XDG_DATA_HOME':str(home/'.local/share'),'NO_AT_BRIDGE':'0','GTK_MODULES':'gail:atk-bridge','PULSE_SERVER':'unix:/work/no-pulse','SPEECHD_CMD':'/work/no-speech-dispatcher','NODE_PATH':'/work/node_modules','NEWSRS_A11Y_ISOLATED':'1'}
x=orca=server=None
try:
 x=subprocess.Popen(['/usr/bin/Xvfb',':97','-screen','0','1024x768x24','-nolisten','tcp','-noreset'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 for _ in range(100):
  if Path('/tmp/.X11-unix/X97').exists():break
  if x.poll() is not None:raise RuntimeError('X server stopped')
  time.sleep(.05)
 else:raise RuntimeError('X server unavailable')
 log=home/'orca.log';orca=subprocess.Popen(['/usr/bin/orca','--debug-file',str(log)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);time.sleep(3)
 if orca.poll() is not None:raise RuntimeError('Orca stopped')
 directory=tempfile.mkdtemp(prefix='newsrs-work-link-browser-')
 server=subprocess.Popen(['/work/project/.venv/bin/python','/work/project/tools/probes/agent_work_link_cleanup_browser_server.py','--disposable-test-data',directory],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 with selectors.DefaultSelector() as selector:
  selector.register(server.stdout,selectors.EVENT_READ)
  if not selector.select(60):raise RuntimeError('Fixture timed out')
  config=json.loads(server.stdout.readline())
 result=subprocess.run(['/usr/bin/node','/work/project/tools/probes/agent_work_link_cleanup_orca_browser.cjs',config['url'],config['request_id']],env=env,capture_output=True,text=True,timeout=90)
 if result.returncode:raise RuntimeError('Browser failed: '+result.stderr[-1600:])
 time.sleep(1)
 if orca.poll() is not None:raise RuntimeError('Orca stopped during test')
 orca.terminate();orca.wait(timeout=10)
 lines=[line.strip() for line in log.read_text(errors='replace').splitlines() if 'SPEECH OUTPUT:' in line]
 checks={name:any(expected in line for line in lines) for name,expected in [('policy','Úklid navržený agentem'),('action','Odstranit pracovní odkaz'),('back','Zpět k návrhu'),('confirm','Potvrdit odstranění'),('lookup','Ověřit výsledek žádosti')]}
 print(json.dumps({'browser':json.loads(result.stdout.splitlines()[-1]),'orca_speech_checks':checks,'speech_lines':len(lines),'private_network':True,'synthetic_data':True},ensure_ascii=False))
 if not all(checks.values()): print('\n'.join(lines),file=sys.stderr)
 if not all(checks.values()):raise RuntimeError('Missing Orca speech: '+str(checks))
finally:
 for process in (server,orca,x):
  if process is not None and process.poll() is None:
   process.terminate()
   try:process.wait(timeout=5)
   except subprocess.TimeoutExpired:process.kill();process.wait()
