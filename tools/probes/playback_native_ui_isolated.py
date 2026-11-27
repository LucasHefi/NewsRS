#!/usr/bin/env python3
"""Exercise UI and native transport on a private, hardware-free PipeWire."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]

def stop(process):
    if process and process.poll() is None:
        process.terminate()
        try: process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=5)

def inner(args):
    runtime = Path(os.environ['XDG_RUNTIME_DIR']).resolve()
    config = Path(os.environ['XDG_CONFIG_HOME']).resolve()
    temporary = Path(tempfile.gettempdir()).resolve()
    if not runtime.is_relative_to(temporary) or not config.is_relative_to(temporary):
        raise RuntimeError('Disposable runtime and config must be in the temporary directory')
    sys.path.insert(0, str(ROOT / 'backend'))
    from newsrs.linux_pulse import Connection
    from newsrs.linux_audio_output import _save_selection
    services = []
    browser = None
    try:
        for command in (['pipewire'], ['wireplumber', '-p', 'policy'], ['pipewire-pulse']):
            services.append(subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        socket = runtime / 'pulse/native'
        deadline = time.monotonic() + 10
        while not socket.exists() and time.monotonic() < deadline:
            if any(process.poll() is not None for process in services): raise RuntimeError('Private PipeWire service exited')
            time.sleep(.1)
        with Connection(socket) as connection:
            if 'PipeWire' not in connection.server()[0]: raise RuntimeError('Not a PipeWire-Pulse server')
            if any(sink.hardware or sink.name != 'auto_null' for sink in connection.sinks()):
                raise RuntimeError('Private server unexpectedly discovered other outputs')
            module = connection.load_null_sink(b'sink_name=newsrs_test rate=48000 channels=2 channel_map=front-left,front-right')
            _save_selection('newsrs_test')
            env = dict(os.environ, NODE_PATH=args.node_path, DBUS_SESSION_BUS_ADDRESS='unix:path=/nonexistent-newsrs-test-bus', NEWSRS_TEST_PRIVATE_AUDIO='1')
            env.pop('DISPLAY', None); env.pop('WAYLAND_DISPLAY', None)
            browser = subprocess.Popen(['node', str(ROOT / 'tools/probes/playback_native_ui_browser.cjs'),
                '--isolated-virtual-sink', '--chromium', args.chromium], cwd=ROOT, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
            first = browser.stdout.readline()
            if not first: raise RuntimeError('Browser exited before reaching sink removal')
            line = json.loads(first)
            if not line.get('remove_sink'): raise RuntimeError('Browser did not reach sink removal')
            connection.unload_module(module)
            output, _ = browser.communicate(timeout=30)
            if browser.returncode: raise RuntimeError('Browser regression failed')
            result = json.loads(output)
            if not result.get('ok'): raise RuntimeError('Browser did not confirm result')
            print(json.dumps({'ok': True, 'private_pipewire': True, 'hardware_sinks': 0, **result}))
    finally:
        stop(browser)
        for process in reversed(services): stop(process)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated', action='store_true')
    parser.add_argument('--inner', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--chromium', required=True)
    parser.add_argument('--node-path', required=True)
    args = parser.parse_args()
    if not args.run_isolated: parser.error('Explicit isolated test required')
    if args.inner: return inner(args)
    with tempfile.TemporaryDirectory(prefix='newsrs-private-pipewire-') as directory:
        root = Path(directory)
        for name in ('runtime', 'config', 'state', 'data'): (root / name).mkdir(mode=0o700)
        env = dict(os.environ, XDG_RUNTIME_DIR=str(root / 'runtime'), XDG_CONFIG_HOME=str(root / 'config'),
                   XDG_STATE_HOME=str(root / 'state'), XDG_DATA_HOME=str(root / 'data'))
        for name in ('PULSE_SERVER', 'PIPEWIRE_REMOTE', 'PIPEWIRE_RUNTIME_DIR'): env.pop(name, None)
        subprocess.run(['dbus-run-session', '--', sys.executable, __file__, '--run-isolated', '--inner',
                        '--chromium', args.chromium, '--node-path', args.node_path], env=env, cwd=ROOT,
                       stdin=subprocess.DEVNULL, check=True, timeout=90)

if __name__ == '__main__': main()
