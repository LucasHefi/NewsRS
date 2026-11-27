"""Run Orca and a synthetic model-progress fixture in a private session."""
import os,socket,subprocess,sys,tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[2]
if sys.argv[1:] not in (['--run-disposable-orca'], ['--run-disposable-orca','--music']):raise SystemExit('Expected --run-disposable-orca [--music].')
music = '--music' in sys.argv
config='''<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd"><busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen><auth>EXTERNAL</auth><standard_session_servicedirs/><policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy><apparmor mode="disabled"/></busconfig>'''
with tempfile.TemporaryDirectory(prefix='newsrs-orca-config-') as directory, socket.socket() as listener:
 conf=Path(directory)/'session.conf';conf.write_text(config)
 listener.bind(('127.0.0.1',0));listener.listen();port=listener.getsockname()[1]
 cmd=['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
      '--ro-bind','/usr','/usr','--ro-bind','/etc','/etc','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
      '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/home','--tmpfs','/var','--tmpfs','/run','--dir','/work','--dir','/work/home','--dir','/work/project',
      '--ro-bind','/opt/google/chrome','/opt/google/chrome','--ro-bind','/home/jolanda/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules','/work/node_modules',
      '--ro-bind',str(root/'backend'),'/work/project/backend','--ro-bind',str(root/'.venv'),'/work/project/.venv',
      '--dir','/work/project/frontend','--ro-bind',str(Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',root/'frontend/dist')).resolve(strict=True)),'/work/project/frontend/dist',
      '--dir','/work/project/tools','--ro-bind',str(root/'tools/probes'),'/work/project/tools/probes',
      '--ro-bind',str(conf),'/work/session.conf','--clearenv','--setenv','PATH','/usr/bin','--setenv','HOME','/work/home','--setenv','LIBGL_ALWAYS_SOFTWARE','1',
      '--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa','--setenv','__EGL_VENDOR_LIBRARY_FILENAMES','/usr/share/glvnd/egl_vendor.d/50_mesa.json',
      '/usr/bin/dbus-run-session','--config-file=/work/session.conf','--','/usr/bin/python3','-I','-S','/work/project/tools/probes/model_progress_orca_worker.py','--isolated-worker',str(port),*(['--music'] if music else [])]
 raise SystemExit(subprocess.call(cmd))
