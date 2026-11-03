"""Own one scoped visual agent and its loopback bridge on Linux."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import secrets
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from uuid import UUID

from newsrs.hls_supervisor import stop_child
from newsrs.parent_death import stop_when_parent_exits
from newsrs.sandbox_visual_bridge import static_file


def main():
    parser = argparse.ArgumentParser(description='Vnitřní dohled nad obrazovým mostem.')
    parser.add_argument('--parent-pid', type=int, required=True)
    parser.add_argument('--scene-id', required=True)
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--allow-current', action='store_true')
    args = parser.parse_args()
    stop = threading.Event()
    try:
        if not sys.platform.startswith('linux') or str(UUID(args.scene_id)) != args.scene_id or not args.dist.is_absolute():
            return 2
        stop_when_parent_exits(args.parent_pid)
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        root = Path(os.environ['NEWSRS_DATA_DIR']).resolve(strict=True)
        info = root.stat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or not (root / 'newsrs.sqlite3').is_file() or not args.dist.is_dir()):
            return 2
        lock_fd = os.open(root / '.visual-bridge.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except (OSError, KeyError, RuntimeError, ValueError):
        return 2
    bridge = server = worker = None
    try:
        info = os.fstat(lock_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            return 2
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({'status': 'busy'}), flush=True)
            return 2
        if stop.is_set():
            return 2
        for key in tuple(os.environ):
            if key.startswith('NEWSRS_AGENT_'):
                os.environ.pop(key)
        token = secrets.token_urlsafe(32)
        os.environ['NEWSRS_AGENT_VISUAL_TOKEN'] = token
        os.environ['NEWSRS_AGENT_VISUAL_SCENE_ID'] = args.scene_id
        if args.allow_current:
            os.environ['NEWSRS_AGENT_VISUAL_NOW_PLAYING'] = '1'
        import uvicorn
        from newsrs.agent_audio_api import app
        app.state.unix_listener = True
        with tempfile.TemporaryDirectory(prefix='newsrs-visual-agent-') as directory:
            # OSTree deploys packaged files using hard links. Take a verified,
            # private snapshot so the bridge itself still reads single-link
            # files and no later package update can change its static output.
            snapshot = Path(directory) / 'visual'
            snapshot.mkdir(mode=0o700)
            for name in ('visual-output.html', 'visual.js', 'visual.css'):
                content = static_file(args.dist, name, allow_hardlinks=True)
                fd = os.open(snapshot / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, 'wb') as output:
                    output.write(content)
            socket_path = Path(directory) / 'visual.sock'
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(socket_path)); os.chmod(socket_path, 0o600); listener.listen(16)
                config = uvicorn.Config(app, proxy_headers=False, access_log=False, log_level='warning', lifespan='off')
                server = uvicorn.Server(config)
                worker = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
                worker.start()
                deadline = time.monotonic() + 10
                while not server.started and worker.is_alive() and not stop.is_set() and time.monotonic() < deadline:
                    stop.wait(.05)
                if not server.started or stop.is_set():
                    return 2
                script = Path(__file__).resolve().with_name('sandbox_visual_bridge.py')
                command = [sys.executable, '-I', '-S', str(script), '--socket', str(socket_path), '--dist', str(snapshot),
                           '--scene-id', args.scene_id, '--allow-local-clients', '--parent-pid', str(os.getpid())]
                if args.allow_current:
                    command.append('--allow-current')
                bridge_env = {key: value for key, value in os.environ.items() if not key.startswith('NEWSRS_AGENT_')}
                bridge = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          env=bridge_env, close_fds=True)
                bridge.stdin.write((token + '\n').encode()); bridge.stdin.close()
                ready, _, _ = select.select([bridge.stdout], [], [], 10)
                if not ready or stop.is_set():
                    return 2
                raw = bridge.stdout.readline(1025)
                if not raw or len(raw) > 1024:
                    return 2
                value = json.loads(raw); url = urlsplit(value['url'])
                if (value.get('scope') != 'visual-scene' or url.scheme != 'http' or url.hostname != '127.0.0.1'
                        or url.username is not None or url.password is not None or not url.port or url.path != '/'
                        or url.query != 'newsrs_visual_scene=' + args.scene_id or url.fragment or bridge.poll() is not None):
                    return 2
                print(json.dumps({'status': 'running', 'port': url.port}), flush=True)
                while not stop.wait(.25):
                    if bridge.poll() is not None or not worker.is_alive():
                        break
                stop_child(bridge); bridge = None
                return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        return 2
    finally:
        stop_child(bridge)
        if server is not None:
            server.should_exit = True
        if worker is not None:
            worker.join(timeout=5)
        os.close(lock_fd)


if __name__ == '__main__':
    sys.exit(main())
