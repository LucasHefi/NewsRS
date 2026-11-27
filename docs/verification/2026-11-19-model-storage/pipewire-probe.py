"""Exercise the real Linux audio endpoints inside an isolated PipeWire session."""
from contextlib import suppress
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Thread
import time

assert os.geteuid() == 0 and not Path('/dev/snd').exists()
assert Path.home() == Path('/tmp/home')
runtime = Path('/tmp/runtime')
runtime.mkdir(mode=0o700)
Path.home().mkdir(mode=0o700)
os.environ['XDG_RUNTIME_DIR'] = str(runtime)
os.environ['XDG_CONFIG_HOME'] = str(Path.home() / 'config')
os.environ['NEWSRS_DATA_DIR'] = '/tmp/newsrs-data'
os.environ['NEWSRS_MUSIC_WORKER_MODE'] = 'external'
from fastapi.testclient import TestClient
from newsrs.db import default_database_path
from newsrs.linux_audio_bridge import Bridge, SOCKET
from newsrs.linux_audio_helper import transact
from newsrs.linux_pulse import Connection
from newsrs.main import app
from newsrs.migrate import upgrade_database

processes = []
try:
    for name in ('pipewire', 'pipewire-pulse', 'wireplumber'):
        processes.append(subprocess.Popen([f'/usr/bin/{name}'], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        time.sleep(.25)
    socket_path = runtime / 'pulse/native'
    for _ in range(50):
        if socket_path.exists():
            break
        assert processes[0].poll() is None and processes[1].poll() is None
        time.sleep(.1)
    with Connection(socket_path) as connection:
        assert 'PipeWire' in connection.server()[0]
        module = connection.load_null_sink(b'sink_name=probe_default rate=48000 channels=2')
        for _ in range(50):
            if connection.server()[1] == 'probe_default':
                break
            time.sleep(.1)
        assert connection.server()[1] == 'probe_default', connection.sinks()

    upgrade_database(default_database_path())
    origin = 'http://127.0.0.1:57111'
    app.state.desktop_origin = origin
    path = '/api/v1/linux-audio-output'
    with TestClient(app, base_url=origin, headers={'Origin': origin}, client=('127.0.0.1', 32001)) as client:
        initial = client.get(path).json()
        assert initial['virtual'] == 'absent' and initial['selected'] is None, initial
        provision = client.post(path + '/virtual')
        assert provision.status_code == 200, provision.text
        assert provision.json()['obs_source'] == 'newsrs_obs.monitor'
        assert client.post(path + '/virtual').json()['virtual'] == 'ready'
        with Connection(socket_path) as connection:
            assert connection.server()[1] == 'probe_default'
        selection = client.put(path, json={'selected': 'newsrs_obs'})
        assert selection.status_code == 200 and selection.json()['selected'] == 'newsrs_obs', selection.text
        test = client.post(path + '/verify', json={'selected': 'newsrs_obs'})
        assert test.status_code == 200 and test.json() == {'device': 'newsrs_obs', 'duration_ms': 400}, test.text
        address = runtime / SOCKET
        address.parent.mkdir(mode=0o700)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(os.fspath(address))
            listener.listen(1)
            listener.settimeout(5)
            def handle_once():
                peer, _ = listener.accept()
                with suppress(EOFError):
                    transact(peer, runtime)
            thread = Thread(target=handle_once, daemon=True)
            thread.start()
            with Bridge(runtime) as bridge:
                sink = next(item for item in bridge.sinks() if item.name == 'newsrs_obs')
                with bridge.playback(sink) as playback:
                    playback.write(b'\1\0\1\0' * 4800)
                    playback.drain()
            thread.join(timeout=5)
            assert not thread.is_alive()
        selection = client.put(path, json={'selected': 'probe_default'})
        assert selection.status_code == 200, selection.text
        with Connection(socket_path) as connection:
            connection.unload_module(module)
        for _ in range(30):
            missing = client.get(path).json()
            if missing['state'] == 'missing':
                break
            time.sleep(.1)
        assert missing['state'] == 'missing' and missing['selected'] == 'probe_default', missing
        assert client.post(path + '/verify', json={'selected': 'probe_default'}).status_code == 409
    print(json.dumps({'provisioned': True, 'idempotent': True, 'default_sink_preserved': True,
                      'verification_pcm_drained': True, 'helper_unix_protocol_pcm_drained': True, 'removed_selection_retained': True,
                      'missing_selection_refused': True, 'physical_audio_devices': False, 'isolated_profile': True}))
finally:
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
