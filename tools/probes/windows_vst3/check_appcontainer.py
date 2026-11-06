"""Exercise AppContainer isolation only on a disposable hosted Windows runner."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 7):
        raise SystemExit('Requires a disposable hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    built = Path(sys.argv[1]).resolve(strict=True)
    if not built.is_relative_to(runner) or built.name != 'newsrs_vst3_appcontainer_probe.exe':
        raise SystemExit('Expected only the freshly built probe.')
    host, plugin, realtime_plugin, crash_plugin, stall_plugin = (Path(value).resolve(strict=True) for value in sys.argv[2:])
    if (not all(path.is_relative_to(runner) for path in (host, plugin, realtime_plugin, crash_plugin, stall_plugin))
            or host.name != 'newsrs_vst3_host.exe' or plugin.name != 'newsrs_vst3_fixture.dll'
            or realtime_plugin.name != 'newsrs_vst3_realtime_fixture.dll'
            or crash_plugin.name != 'newsrs_vst3_crash_fixture.dll'
            or stall_plugin.name != 'newsrs_vst3_stall_fixture.dll'):
        raise SystemExit('Expected only the freshly built host and synthetic effect.')
    from check import classes, invoke
    control = invoke(host, plugin, '--list')
    if control.returncode:
        raise RuntimeError('Unrestricted host control failed')
    expected = classes(control.stdout)
    samples = [(i % 127 - 63) / 128 for i in range(1536 * 2)]
    payload = b''.join(struct.pack('<I', 512) + struct.pack('<1024f', *samples[i:i + 1024])
                       for i in range(0, len(samples), 1024)) + struct.pack('<I', 0)
    identifier = expected['Synthetic fixed delay']
    rendered = invoke(host, plugin, identifier, payload)
    if rendered.returncode:
        raise RuntimeError('Unrestricted host audio control failed')
    expected_audio = b'NRSV3\x02\x00\x00' + struct.pack('<I', 513)
    delayed = [0.0] * (513 * 2) + samples[:(1536 - 513) * 2]
    expected_audio += b''.join(struct.pack('<I', 512) + struct.pack('<1024f', *delayed[i:i + 1024])
                               for i in range(0, len(delayed), 1024))
    if rendered.stdout != expected_audio:
        raise RuntimeError('Unrestricted host produced unexpected audio')
    realtime_mode = '--realtime=' + identifier
    expected_realtime = b'NRSV3\x04\x00\x00' + expected_audio[8:]
    offline_refused = invoke(host, realtime_plugin, identifier, payload)
    realtime_control = invoke(host, realtime_plugin, realtime_mode, payload)
    if offline_refused.returncode != 10 or offline_refused.stdout or realtime_control.returncode or realtime_control.stdout != expected_realtime:
        raise RuntimeError('Unrestricted realtime-only fixture control failed')
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'backend'))
    from newsrs.windows_files import create_private_directory, hold_directory
    from appcontainer_stream import exercise
    with tempfile.TemporaryDirectory(prefix='newsrs-appcontainer-', dir=runner) as temporary:
        root = Path(temporary); app = root/'app'; private = root/'private'
        with hold_directory(root):
            create_private_directory(app); create_private_directory(private)
        executable = app/'probe.exe'; shutil.copyfile(built, executable)
        host_copy = app/'host.exe'; plugin_copy = app/'fixture.dll'
        shutil.copyfile(host, host_copy); shutil.copyfile(plugin, plugin_copy)
        realtime_copy = app/'realtime-fixture.dll'; shutil.copyfile(realtime_plugin, realtime_copy)
        crash_copy = app/'crash-fixture.dll'; shutil.copyfile(crash_plugin, crash_copy)
        stall_copy = app/'stall-fixture.dll'; shutil.copyfile(stall_plugin, stall_copy)
        secret = private/'synthetic-secret'; secret.write_bytes(b'synthetic-only')
        audio_input = private/'audio-input'; audio_input.write_bytes(payload)
        with closing(socket.socket()) as listener:
            # Each unrestricted parent performs one successful connection;
            # leave room for all five controls without filling the backlog.
            listener.bind(('127.0.0.1', 0)); listener.listen(16)
            for selected_plugin, mode, input_path, output in [
                    (plugin_copy, '--list', 'NUL', private/'host-output'),
                    (plugin_copy, identifier, str(audio_input), private/'audio-output'),
                    (realtime_copy, realtime_mode, str(audio_input), private/'realtime-output')]:
                print('appcontainer control:', mode, flush=True)
                result = subprocess.run([str(executable), str(executable), str(app), str(secret), str(listener.getsockname()[1]),
                                         str(host_copy), str(selected_plugin), str(output), mode, input_path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
                if result.returncode:
                    raise RuntimeError(f'AppContainer probe failed ({result.returncode}): ' + result.stderr.decode(errors='replace')[-500:])
                if json.loads(result.stdout) != {'appcontainer_file_network_negative_controls':True, 'profile_removed':True}:
                    raise RuntimeError('Unexpected AppContainer probe result')
            for fault, selected in [('crash', crash_copy), ('stall', stall_copy)]:
                print('appcontainer fault:', fault, flush=True)
                result = exercise(executable, app, secret, listener.getsockname()[1], host_copy, selected,
                                  private/(fault + '-stream'), realtime_mode, payload, expected_realtime, fault=fault)
                if result != {'fault':fault, 'completed_blocks':1, 'tracked_host_terminated':True, 'profile_removed':True}:
                    raise RuntimeError('Unexpected confined failure result')
        if secret.read_bytes() != b'synthetic-only' or (app/'child-write-test').exists():
            raise RuntimeError('Probe unexpectedly changed test files')
        if classes((private/'host-output').read_bytes()) != expected:
            raise RuntimeError('Restricted host class listing differs from control')
        if (private/'audio-output').read_bytes() != expected_audio:
            raise RuntimeError('Restricted host audio differs from expected delayed stereo output')
        if (private/'realtime-output').read_bytes() != expected_realtime:
            raise RuntimeError('Restricted realtime-mode output differs from expected delayed stereo output')
    print(json.dumps({'appcontainer_disposable_isolation_probe':True, 'parent_controls_passed':True,
                      'synthetic_vst3_classes_match':True, 'synthetic_delayed_stereo_matches':True,
                      'realtime_mode_fixture_matches':True,
                      'confined_crash_terminated_and_profile_removed':True,
                      'confined_stall_terminated_and_profile_removed':True}), flush=True)


if __name__ == '__main__': main()
