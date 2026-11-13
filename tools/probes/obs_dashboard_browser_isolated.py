"""Actual system OBS and browser dashboard, isolated from the host network and profile."""
import socket,subprocess,sys
from pathlib import Path
root=Path(__file__).resolve().parents[2]
if sys.argv[1:]!=['--run-disposable-dashboard']:raise SystemExit('Expected --run-disposable-dashboard.')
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
      '--ro-bind',str(root/'tools/probes/obs_dashboard_browser_worker.py'),'/work/worker.py',
      '--ro-bind',str(root/'tools/probes/obs_dashboard_real_browser.cjs'),'/work/browser.cjs',
      '--clearenv','--setenv','PATH','/usr/bin','--setenv','NODE_PATH','/work/node_modules','--setenv','HOME','/work/home',
      '--setenv','LIBGL_ALWAYS_SOFTWARE','1','--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa',
      '--setenv','__EGL_VENDOR_LIBRARY_FILENAMES','/usr/share/glvnd/egl_vendor.d/50_mesa.json',
      '/usr/bin/python3','-I','-S','/work/worker.py','--isolated-worker',str(port)]
 raise SystemExit(subprocess.call(cmd))
