"""Launch an isolated system OBS and NewsRS only for synthetic M3U verification."""
import socket,subprocess,sys
from pathlib import Path
root=Path(__file__).resolve().parents[2]
if sys.argv[1:]!=['--run-disposable-obs-sync']:raise SystemExit('Expected --run-disposable-obs-sync.')
with socket.socket() as listener:
 listener.bind(('127.0.0.1',0));listener.listen();port=listener.getsockname()[1]
 cmd=['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
      '--ro-bind','/usr','/usr','--ro-bind','/etc','/etc','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
      '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/home','--tmpfs','/var','--tmpfs','/run','--dir','/work','--dir','/work/home',
      '--ro-bind',str(root/'backend'),'/work/backend','--ro-bind',str(root/'.venv/lib/python3.14/site-packages'),'/work/packages',
      '--ro-bind',str(root/'tools/probes/obs_sync_real_worker.py'),'/work/probe.py',
      '--ro-bind',str(root/'tools/probes/obs_sync_review_browser.cjs'),'/work/review.cjs',
      '--ro-bind',str(root/'frontend/dist'),'/work/frontend',
      '--ro-bind','/opt/google/chrome','/opt/google/chrome',
      '--ro-bind','/home/jolanda/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules','/work/node_modules',
      '--ro-bind','/opt/Open Design/resources/app/node_modules/@ffmpeg-installer/linux-x64/ffmpeg','/work/ffmpeg',
      '--clearenv','--setenv','PATH','/usr/bin','--setenv','HOME','/work/home','--setenv','NODE_PATH','/work/node_modules','--setenv','LIBGL_ALWAYS_SOFTWARE','1',
      '--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa','--setenv','__EGL_VENDOR_LIBRARY_FILENAMES','/usr/share/glvnd/egl_vendor.d/50_mesa.json',
      '/usr/bin/python3','-I','-S','/work/probe.py','--isolated-worker',str(port)]
 raise SystemExit(subprocess.call(cmd))
