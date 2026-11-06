"""Cooperative Windows child for a supervised local playlist bridge.

The parent must assign this process to a job before sending ``start\n``, hold
its process handle throughout the session, and authenticate the pipe client.
The child authenticates the inherited server handle before using the pipe.
"""
import json
from pathlib import Path
import re
import sys
import threading

from newsrs.windows_audio_pipe_client import AudioPipeClient
from newsrs.windows_bridge_control import dispatch, parse_control
from newsrs.windows_pipe_peer import require_pipe_peer

_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
_PIPE = re.compile(r'\\\\\.\\pipe\\newsrs-audio-[0-9a-f]{32}\Z', re.ASCII)


def validate_config(value):
    required = {'pipe', 'server_handle', 'audio', 'playlist', 'playback', 'ffmpeg'}
    if not isinstance(value, dict) or set(value) not in (required, required | {'effect'}):
        raise ValueError('Invalid bridge configuration')
    if (not isinstance(value['pipe'], str) or not _PIPE.fullmatch(value['pipe'])
            or type(value['server_handle']) is not int or value['server_handle'] <= 0
            or any(not isinstance(value[key], str) or not _TOKEN.fullmatch(value[key])
                   for key in ('audio', 'playlist', 'playback'))
            or len({value['audio'], value['playlist'], value['playback']}) != 3
            or not isinstance(value['ffmpeg'], str)):
        raise ValueError('Invalid bridge configuration')
    ffmpeg = Path(value['ffmpeg'])
    if not ffmpeg.is_absolute() or not ffmpeg.is_file():
        raise ValueError('Invalid encoder')
    return ffmpeg


def build_internal_effect(value):
    """Build an explicitly provisioned test effect; this is not a sandbox."""
    from newsrs.windows_live_vst3 import WindowsLiveEffect
    from newsrs.windows_yue_inputs import ExpectedInput
    from newsrs.vst3_parameters import normalize_parameters
    fields = {'host', 'plugin', 'host_size', 'plugin_size', 'host_sha256', 'plugin_sha256',
              'class_id', 'bundle', 'parameters', 'on_failure'}
    if not isinstance(value, dict) or set(value) != fields or value['on_failure'] not in ('stop', 'dry'):
        raise ValueError('Invalid internal effect configuration')
    for name in ('host', 'plugin'):
        path, size, digest = value[name], value[name+'_size'], value[name+'_sha256']
        if (not isinstance(path, str) or len(path) > 4096 or not Path(path).is_absolute()
                or '..' in Path(path).parts or type(size) is not int or not 0 < size <= 16 * 1024**3
                or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)):
            raise ValueError('Invalid internal effect file')
    if (not isinstance(value['class_id'], str) or not re.fullmatch(r'[0-9A-Fa-f]{32}', value['class_id'])
            or (value['bundle'] is not None and (not isinstance(value['bundle'], str)
                or len(value['bundle']) > 4096 or not Path(value['bundle']).is_absolute()))):
        raise ValueError('Invalid internal effect identity')
    parameters = normalize_parameters(value['parameters'])
    host = ExpectedInput(Path(value['host']), value['host_size'], value['host_sha256'])
    plugin = ExpectedInput(Path(value['plugin']), value['plugin_size'], value['plugin_sha256'])
    return WindowsLiveEffect(host, plugin, value['class_id'], parameters=parameters,
                             plugin_bundle=Path(value['bundle']) if value['bundle'] else None)


def main():
    if sys.platform != 'win32': return 2
    pipe = server = worker = None
    try:
        if sys.stdin.buffer.readline(7) != b'start\n': return 2
        raw = sys.stdin.buffer.readline(65537)
        if not raw.endswith(b'\n') or len(raw) > 65536: return 2
        config = json.loads(raw)
        ffmpeg = validate_config(config)
        import win32con
        import win32file
        pipe = win32file.CreateFile(config['pipe'], win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                    0, None, win32con.OPEN_EXISTING, 0, None)
        require_pipe_peer(int(pipe), config['server_handle'], peer='server')
        def write(data):
            error, written = win32file.WriteFile(pipe, data)
            if error: raise OSError('Pipe write failed')
            return written
        client = AudioPipeClient(lambda size: win32file.ReadFile(pipe, size)[1], write)
        # The bridge scripts are also shipped for isolated execution.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from sandbox_hls_bridge import HlsServer
        server = HlsServer(0, None, config['audio'], config['playlist'], ffmpeg,
                           playback_token=config['playback'])
        if 'effect' in config:
            server.effect_client = build_internal_effect(config['effect'])
            server.effect_on_failure = config['effect']['on_failure']
            server.live_effect_status = {'state':'ready', 'latency_frames':None, 'clipped_samples':0}
        server.pipe_client = client
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        print(json.dumps({'status': 'running', 'port': server.server_port}), flush=True)
        # EOF is also a stop request; all controls use this inherited pipe.
        while True:
            command = sys.stdin.buffer.readline(1025)
            if command in (b'stop\n', b''): return 0
            result = dispatch(server, parse_control(command))
            sys.stdout.buffer.write(json.dumps(result, separators=(',', ':')).encode('ascii') + b'\n')
            sys.stdout.buffer.flush()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return 2
    finally:
        if server is not None:
            server.stopping.set()
            server.shutdown()
            server.live_done.wait(timeout=5)
            server.server_close()
        if pipe is not None: pipe.Close()
        if worker is not None: worker.join(timeout=2)


if __name__ == '__main__':
    sys.exit(main())
