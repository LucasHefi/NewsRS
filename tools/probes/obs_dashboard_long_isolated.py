"""Actual system OBS and browser dashboard, isolated from the host network and profile."""
import argparse,socket,subprocess,sys
from pathlib import Path
root=Path(__file__).resolve().parents[2]
parser=argparse.ArgumentParser()
parser.add_argument('--run-disposable-long-dashboard',action='store_true')
parser.add_argument('--seconds',type=int,default=180,help='Observation time, 180–7200 seconds in 30-second steps')
parser.add_argument('--restart-output',action='store_true',help='Stop and restart the private synthetic stream after observation')
args=parser.parse_args()
if not args.run_disposable_long_dashboard or args.seconds<180 or args.seconds>7200 or args.seconds%30:parser.error('Explicit disposable run and valid observation time required.')
with socket.socket() as listener:
 listener.bind(('127.0.0.1',0));listener.listen();port=listener.getsockname()[1]
 cmd=['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
      '--ro-bind','/usr','/usr','--ro-bind','/etc','/etc','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
      '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/home','--tmpfs','/var','--tmpfs','/run','--dir','/work','--dir','/work/home',
      '--ro-bind','/opt/google/chrome','/opt/google/chrome',
      '--ro-bind','/opt/Open Design/resources/app/node_modules/@ffmpeg-installer/linux-x64/ffmpeg','/work/ffmpeg',
      '--ro-bind','/home/jolanda/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules','/work/node_modules',
      '--ro-bind',str(root/'backend'),'/work/backend','--ro-bind',str(root/'.venv/lib/python3.14/site-packages'),'/work/packages',
      '--ro-bind',str(root/'frontend/dist'),'/work/frontend',
      '--ro-bind',str(root/'tools/probes/obs_dashboard_long_worker.py'),'/work/worker.py',
      '--ro-bind',str(root/'tools/probes/obs_dashboard_real_browser.cjs'),'/work/browser.cjs',
      '--clearenv','--setenv','PATH','/usr/bin','--setenv','NODE_PATH','/work/node_modules','--setenv','HOME','/work/home','--setenv','NEWSRS_TEST_SOAK_SECONDS',str(args.seconds),
      '--setenv','LIBGL_ALWAYS_SOFTWARE','1','--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa',
      '--setenv','NEWSRS_TEST_RESTART_OUTPUT','1' if args.restart_output else '0',
      '--setenv','__EGL_VENDOR_LIBRARY_FILENAMES','/usr/share/glvnd/egl_vendor.d/50_mesa.json',
      '/usr/bin/python3','-I','-S','/work/worker.py','--isolated-worker',str(port)]
 raise SystemExit(subprocess.call(cmd))
