"""Run an isolated real OBS and MCP direct-status probe without host access."""
import socket
import subprocess
import sys
from pathlib import Path

if sys.argv[1:] != ['--run-disposable-obs']:
    raise SystemExit('Expected --run-disposable-obs.')
root = Path(__file__).resolve().parents[2]
with socket.socket() as listener:
    listener.bind(('127.0.0.1', 0)); listener.listen()
    port = listener.getsockname()[1]
    command = ['bwrap', '--die-with-parent', '--unshare-all', '--new-session', '--uid', '0', '--gid', '0',
               '--ro-bind', '/usr', '/usr', '--ro-bind', '/etc', '/etc', '--symlink', 'usr/bin', '/bin',
               '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc',
               '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/home', '--tmpfs', '/var', '--tmpfs', '/run',
               '--dir', '/work', '--dir', '/work/home', '--ro-bind', str(root/'backend'), '/work/backend',
               '--ro-bind', str(root/'.venv/lib/python3.14/site-packages'), '/work/packages',
               '--ro-bind', str(root/'tools/probes/obs_direct_mcp_worker.py'), '/work/worker.py',
               '--clearenv', '--setenv', 'PATH', '/usr/bin', '--setenv', 'HOME', '/work/home',
               '--setenv', 'LIBGL_ALWAYS_SOFTWARE', '1', '--setenv', '__GLX_VENDOR_LIBRARY_NAME', 'mesa',
               '--setenv', '__EGL_VENDOR_LIBRARY_FILENAMES', '/usr/share/glvnd/egl_vendor.d/50_mesa.json',
               '/usr/bin/python3', '-I', '-S', '/work/worker.py', str(port)]
    raise SystemExit(subprocess.call(command))
