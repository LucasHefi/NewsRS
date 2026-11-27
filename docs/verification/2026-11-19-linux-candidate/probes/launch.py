"""Run Orca, Chromium and a synthetic playlist fixture in a private session."""
import socket,subprocess,sys,tempfile
from pathlib import Path
root=Path('/run/media/jolanda/Work/Projekty/NewsRS')
work=Path(__file__).resolve().parent
if sys.argv[1:]!=['--run-disposable-orca']:raise SystemExit('Expected --run-disposable-orca.')
config='''<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd"><busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen><auth>EXTERNAL</auth><standard_session_servicedirs/><policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy><apparmor mode="disabled"/></busconfig>'''
with tempfile.TemporaryDirectory(prefix='newsrs-orca-config-') as directory, socket.socket() as listener:
 conf=Path(directory)/'session.conf';conf.write_text(config)
 listener.bind(('127.0.0.1',0));listener.listen();port=listener.getsockname()[1]
 cmd=['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
      '--ro-bind','/usr','/usr','--ro-bind','/etc','/etc','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
      '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/home','--tmpfs','/var','--tmpfs','/run','--dir','/work','--dir','/work/home','--dir','/work/project',
      '--ro-bind','/opt/google/chrome','/opt/google/chrome','--ro-bind','/home/jolanda/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules','/work/node_modules',
      '--ro-bind',str(root/'backend'),'/work/project/backend','--ro-bind',str(root/'.venv'),'/work/project/.venv',
      '--dir','/work/project/frontend','--ro-bind',str(root/'frontend/dist'),'/work/project/frontend/dist',
      '--dir','/work/project/tools','--ro-bind',str(root/'tools/probes'),'/work/project/tools/probes',
      '--ro-bind',str(work/'worker.py'),'/work/project/tools/probes/playlist_orca_worker.py',
      '--ro-bind',str(work/'browser.cjs'),'/work/project/tools/probes/playlist_orca_browser.cjs',
      '--ro-bind',str(conf),'/work/session.conf','--clearenv','--setenv','PATH','/usr/bin','--setenv','HOME','/work/home','--setenv','LIBGL_ALWAYS_SOFTWARE','1',
      '--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa','--setenv','__EGL_VENDOR_LIBRARY_FILENAMES','/usr/share/glvnd/egl_vendor.d/50_mesa.json',
      '/usr/bin/dbus-run-session','--config-file=/work/session.conf','--','/usr/bin/python3','-I','-S','/work/project/tools/probes/playlist_orca_worker.py','--isolated-worker',str(port)]
 raise SystemExit(subprocess.call(cmd))
