"""Supervise a local Windows playlist bridge in a separate backend process.

The caller must bound startup, retain the supervisor process, and terminate it
if it does not respond. The bridge and encoder are owned by a Windows job.
The local lifecycle API starts and stops this supervisor.
"""
import json
import os
from contextlib import ExitStack
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import sysconfig
import threading
import time


def serve_audio_pipe(server, app, child, disconnected):
    """Serve until the child disconnects, including its shutdown cleanup."""
    try:
        server.connect(child._handle)
        while True:
            server.respond(app, server.receive())
    except Exception:
        pass
    finally:
        disconnected.set()


def run(ffmpeg, *, internal_effect=None):
    """Supervise the bridge; internal_effect is only for trusted callers."""
    import win32api
    from newsrs.windows_audio_pipe_server import WindowsAudioPipeServer
    from newsrs.windows_bridge_control import parse_control
    from newsrs.windows_bridge_lock import hold_bridge_lock
    from newsrs.windows_files import hold_directory, require_private_directory_acl
    from newsrs.windows_process_job import WindowsProcessJob

    root = Path(os.environ['NEWSRS_DATA_DIR']).absolute()
    ffmpeg = Path(ffmpeg)
    site_dir = Path(os.environ.get('NEWSRS_INTERNAL_PYTHON_SITE', sysconfig.get_path('purelib')))
    if not ffmpeg.is_absolute() or not ffmpeg.is_file() or not (root / 'newsrs.sqlite3').is_file():
        raise ValueError('Invalid local inputs')
    if not site_dir.is_absolute() or not site_dir.is_dir():
        raise ValueError('Invalid runtime dependencies')
    with hold_directory(root), ExitStack() as locks:
        require_private_directory_acl(root)
        locks.enter_context(hold_bridge_lock(root))
        for key in tuple(os.environ):
            if key.startswith('NEWSRS_AGENT_'): del os.environ[key]
        tokens = {name: secrets.token_urlsafe(32) for name in ('audio', 'playlist', 'playback')}
        for name, token in tokens.items(): os.environ['NEWSRS_AGENT_' + name.upper() + '_TOKEN'] = token
        from newsrs.agent_audio_api import app
        server = WindowsAudioPipeServer()
        job = child = pipe_thread = None
        stopping = threading.Event()
        disconnected = threading.Event()
        try:
            job = WindowsProcessJob()
            owner = win32api.OpenProcess(0x1000 | 0x100000, True, os.getpid())
            try:
                startup = subprocess.STARTUPINFO()
                startup.lpAttributeList = {'handle_list': [int(owner)]}
                bootstrap = ("import runpy,site,sys; site.addsitedir(sys.argv.pop(1)); sys.path.insert(0,sys.argv.pop(1)); "
                             "runpy.run_module('newsrs.windows_hls_bridge',run_name='__main__')")
                env = {key:value for key, value in os.environ.items()
                       if not key.startswith('NEWSRS_AGENT_') and key != 'NEWSRS_DATA_DIR'}
                child = job.start_cooperative([sys._base_executable, '-I', '-c', bootstrap,
                    str(site_dir), str(Path(__file__).resolve().parents[1])], stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, env=env, close_fds=True, startupinfo=startup)
                config = {'pipe':server.name, 'server_handle':int(owner), 'ffmpeg':str(ffmpeg), **tokens}
                if internal_effect is not None:
                    config['effect'] = internal_effect
                child.stdin.write(json.dumps(config, separators=(',', ':')).encode('utf-8') + b'\n')
                child.stdin.flush()
            finally:
                owner.Close()

            pipe_thread = threading.Thread(target=serve_audio_pipe, args=(server, app, child, disconnected),
                                           name='newsrs-windows-audio-pipe', daemon=True)
            pipe_thread.start()
            lines = queue.Queue(maxsize=1)
            threading.Thread(target=lambda: lines.put(child.stdout.readline(1025)), daemon=True).start()
            deadline = time.monotonic() + 15
            while True:
                if disconnected.is_set() or child.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('Bridge failed to start')
                try: raw = lines.get(timeout=.1); break
                except queue.Empty: pass
            value = json.loads(raw)
            if (not isinstance(value, dict) or set(value) != {'status', 'port'} or value['status'] != 'running'
                    or type(value['port']) is not int or not 1 <= value['port'] <= 65535):
                raise RuntimeError('Invalid bridge readiness')
            print(json.dumps(value), flush=True)
            def stop_input():
                try:
                    while True:
                        command = sys.stdin.buffer.readline(1025)
                        if command in (b'stop\n', b''): return
                        parse_control(command)
                        child.stdin.write(command); child.stdin.flush()
                        reply = child.stdout.readline(1025)
                        if not reply.endswith(b'\n') or len(reply) > 1024:
                            return
                        sys.stdout.buffer.write(reply); sys.stdout.buffer.flush()
                except (OSError, ValueError, TypeError):
                    pass
                finally:
                    stopping.set()
            threading.Thread(target=stop_input, name='newsrs-windows-audio-stop', daemon=True).start()
            while not stopping.wait(.2):
                if child.poll() is not None or disconnected.is_set(): return 2
            return 0
        finally:
            stopping.set()
            if child is not None and child.poll() is None:
                try:
                    child.stdin.write(b'stop\n'); child.stdin.flush()
                    child.wait(timeout=6)
                except (OSError, subprocess.SubprocessError):
                    pass
            if job is not None: job.close()
            if child is not None:
                if child.poll() is None: child.wait(timeout=5)
                for stream in (child.stdin, child.stdout, child.stderr):
                    if stream is not None: stream.close()
            if pipe_thread is not None: pipe_thread.join(timeout=3)
            server.close()


def main():
    if sys.platform != 'win32' or len(sys.argv) != 3 or sys.argv[1] != '--ffmpeg': return 2
    from newsrs.windows_bridge_lock import BridgeBusyError
    try:
        return run(sys.argv[2])
    except BridgeBusyError:
        print(json.dumps({'status':'busy'}), flush=True)
        return 2
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError):
        return 2


if __name__ == '__main__': sys.exit(main())
