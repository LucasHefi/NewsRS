"""Exercise AppContainer isolation only on a disposable hosted Windows runner."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 4):
        raise SystemExit('Requires a disposable hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    built = Path(sys.argv[1]).resolve(strict=True)
    if not built.is_relative_to(runner) or built.name != 'newsrs_vst3_appcontainer_probe.exe':
        raise SystemExit('Expected only the freshly built probe.')
    host, plugin = (Path(value).resolve(strict=True) for value in sys.argv[2:])
    if (not host.is_relative_to(runner) or not plugin.is_relative_to(runner)
            or host.name != 'newsrs_vst3_host.exe' or plugin.name != 'newsrs_vst3_fixture.dll'):
        raise SystemExit('Expected only the freshly built host and synthetic effect.')
    from check import classes, invoke
    control = invoke(host, plugin, '--list')
    if control.returncode:
        raise RuntimeError('Unrestricted host control failed')
    expected = classes(control.stdout)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'backend'))
    from newsrs.windows_files import create_private_directory, hold_directory
    with tempfile.TemporaryDirectory(prefix='newsrs-appcontainer-', dir=runner) as temporary:
        root = Path(temporary); app = root/'app'; private = root/'private'
        with hold_directory(root):
            create_private_directory(app); create_private_directory(private)
        executable = app/'probe.exe'; shutil.copyfile(built, executable)
        host_copy = app/'host.exe'; plugin_copy = app/'fixture.dll'
        shutil.copyfile(host, host_copy); shutil.copyfile(plugin, plugin_copy)
        secret = private/'synthetic-secret'; secret.write_bytes(b'synthetic-only')
        with closing(socket.socket()) as listener:
            listener.bind(('127.0.0.1', 0)); listener.listen(4)
            result = subprocess.run([str(executable), str(executable), str(app), str(secret), str(listener.getsockname()[1]),
                                     str(host_copy), str(plugin_copy), str(private/'host-output')],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
        if result.returncode:
            raise RuntimeError(f'AppContainer probe failed ({result.returncode}): ' + result.stderr.decode(errors='replace')[-500:])
        if json.loads(result.stdout) != {'appcontainer_file_network_negative_controls':True, 'profile_removed':True}:
            raise RuntimeError('Unexpected AppContainer probe result')
        if secret.read_bytes() != b'synthetic-only' or (app/'child-write-test').exists():
            raise RuntimeError('Probe unexpectedly changed test files')
        if classes((private/'host-output').read_bytes()) != expected:
            raise RuntimeError('Restricted host class listing differs from control')
    print(json.dumps({'appcontainer_disposable_isolation_probe':True, 'parent_controls_passed':True,
                      'synthetic_vst3_classes_match':True}), flush=True)


if __name__ == '__main__': main()
