"""Own a local scoped agent and HLS bridge for one backend process on Linux."""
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

from newsrs.parent_death import stop_when_parent_exits


def stop_child(process):
    if process is None:
        return
    if process.poll() is None:
        try:
            process.terminate()
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=7)
    except subprocess.TimeoutExpired:
        process.kill(); process.wait(timeout=4)
    for stream in (process.stdin, process.stdout, process.stderr):
        if stream and not stream.closed:
            stream.close()


def main():
    parser = argparse.ArgumentParser(description='Vnitřní dohled nad místním HLS mostem.')
    parser.add_argument('--parent-pid', type=int, required=True)
    parser.add_argument('--ffmpeg', type=Path, required=True)
    parser.add_argument('--control-fd', type=int, required=True)
    args = parser.parse_args()
    if not sys.platform.startswith('linux') or not args.ffmpeg.is_absolute() or args.control_fd < 3:
        return 2
    stop = threading.Event()
    try:
        stop_when_parent_exits(args.parent_pid)
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        root = Path(os.environ['NEWSRS_DATA_DIR']).resolve(strict=True)
        info = root.stat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or not (root / 'newsrs.sqlite3').is_file() or not args.ffmpeg.is_file()
                or not os.access(args.ffmpeg, os.X_OK)):
            return 2
        lock_fd = os.open(root / '.hls-bridge.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except (OSError, KeyError, RuntimeError, ValueError):
        return 2
    bridge = None; server = None; worker = None; effect_worker = None; effect_socket = None
    try:
        info = os.fstat(lock_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            return 2
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({'status':'busy'}), flush=True)
            return 2
        if stop.is_set():
            return 2
        # The first packet is a bounded configuration sent by the backend;
        # subsequent control packets go directly to the bridge. No network
        # client can select a plugin or issue effect commands.
        control = socket.socket(fileno=args.control_fd)
        try:
            control.settimeout(5)
            packet, _, flags, _ = control.recvmsg(65537)
            if not packet or len(packet) > 65536 or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
                return 2
            value = json.loads(packet)
            if value is not None:
                from newsrs.live_vst3_config import LiveVst3Config
                config = LiveVst3Config.model_validate(value)
                if not config.confirmed:
                    return 2
                effect_config = config.model_dump()
            else:
                effect_config = None
        finally:
            control.settimeout(None)
            control.detach()
        for key in tuple(os.environ):
            if key.startswith('NEWSRS_AGENT_'):
                os.environ.pop(key)
        audio_token = secrets.token_urlsafe(32); playlist_token = secrets.token_urlsafe(32); playback_token = secrets.token_urlsafe(32)
        os.environ['NEWSRS_AGENT_AUDIO_TOKEN'] = audio_token
        os.environ['NEWSRS_AGENT_PLAYLIST_TOKEN'] = playlist_token
        os.environ['NEWSRS_AGENT_PLAYBACK_TOKEN'] = playback_token
        import uvicorn
        from newsrs.agent_audio_api import app
        app.state.unix_listener = True
        with tempfile.TemporaryDirectory(prefix='newsrs-hls-agent-') as directory:
            socket_path = Path(directory) / 'audio.sock'
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(socket_path)); os.chmod(socket_path, 0o600); listener.listen(16)
                config = uvicorn.Config(app, proxy_headers=False, access_log=False, log_level='warning', lifespan='off')
                server = uvicorn.Server(config)
                worker = threading.Thread(target=server.run, kwargs={'sockets':[listener]}, daemon=True)
                worker.start()
                deadline = time.monotonic() + 10
                while not server.started and worker.is_alive() and not stop.is_set() and time.monotonic() < deadline:
                    stop.wait(.05)
                if not server.started or stop.is_set():
                    return 2
                script = Path(__file__).resolve().with_name('sandbox_hls_bridge.py')
                bridge_env = {key: value for key, value in os.environ.items() if not key.startswith('NEWSRS_AGENT_')}
                command = [sys.executable, '-I', '-S', str(script), '--socket', str(socket_path),
                    '--ffmpeg', str(args.ffmpeg), '--allow-local-clients', '--coordinate-playback', '--parent-pid', str(os.getpid()),
                    '--control-fd', str(args.control_fd)]
                fds = [args.control_fd]
                if effect_config is not None:
                    from newsrs.live_vst3_worker import serve_live_vst3
                    effect_socket, bridge_effect_socket = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                    effect_worker = threading.Thread(target=serve_live_vst3, args=(effect_socket, effect_config), daemon=True)
                    effect_worker.start()
                    command.extend(['--effect-fd', str(bridge_effect_socket.fileno())])
                    command.extend(['--effect-on-failure', effect_config['on_failure']])
                    fds.append(bridge_effect_socket.fileno())
                try:
                    bridge = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, env=bridge_env, close_fds=True, pass_fds=tuple(fds))
                finally:
                    if effect_config is not None:
                        bridge_effect_socket.close()
                os.close(args.control_fd)
                bridge.stdin.write((audio_token+'\n'+playlist_token+'\n'+playback_token+'\n').encode()); bridge.stdin.close()
                ready, _, _ = select.select([bridge.stdout], [], [], 10)
                if not ready or stop.is_set():
                    return 2
                raw = bridge.stdout.readline(1025)
                if not raw or len(raw) > 1024:
                    return 2
                value = json.loads(raw); url = urlsplit(value['url'])
                if (value.get('scope') != 'approved-playlist-hls' or url.scheme != 'http' or url.hostname != '127.0.0.1'
                        or url.username is not None or url.password is not None or not url.port or url.path != '/hls/index.m3u8'
                        or url.query or url.fragment or bridge.poll() is not None):
                    return 2
                print(json.dumps({'status':'running','port':url.port}), flush=True)
                while not stop.wait(.25):
                    if bridge.poll() is not None or not worker.is_alive():
                        break
                # Stop the live bridge while its authenticated Unix agent is
                # still listening; its handler releases the playback lease.
                stop_child(bridge)
                bridge = None
                return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        return 2
    finally:
        stop_child(bridge)
        if server is not None:
            server.should_exit = True
        if worker is not None:
            worker.join(timeout=5)
        if effect_worker is not None:
            effect_worker.join(timeout=3)
        if effect_socket is not None:
            try: effect_socket.close()
            except OSError: pass
        os.close(lock_fd)


if __name__ == '__main__':
    sys.exit(main())
