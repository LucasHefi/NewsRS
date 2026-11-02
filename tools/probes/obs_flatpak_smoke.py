#!/usr/bin/env python3
"""Historical OBS Flatpak probe. Execution is disabled pending proven isolation."""
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time


def main():
    print('OBS probe disabled: profile and portal isolation must be proven before running.', file=sys.stderr)
    return 2


def _historical_unsafe_main():
    workspace = Path(__file__).resolve().parents[2]
    client = Path(__file__).with_name("obs_websocket_probe.py")
    with tempfile.TemporaryDirectory(prefix="newsrs-obs-flatpak-", dir=workspace) as temporary:
        root = Path(temporary)
        for folder in ("config/obs-studio/plugin_config/obs-websocket", "data", "cache", "runtime"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        (root / "runtime").chmod(0o700)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        password = secrets.token_urlsafe(32)
        test_plugin = None
        if len(sys.argv) > 1:
            original = Path(sys.argv[1]).resolve(strict=True)
            plugin_dir = root / "plugins"
            plugin_dir.mkdir()
            for name in (original.name, "liblsp-plugins-vst2.so"):
                shutil.copy2(original.parent / name, plugin_dir / name)
            test_plugin = plugin_dir / original.name
        (root / "config/obs-studio/plugin_config/obs-websocket/config.json").write_text(json.dumps({
            "first_load": False, "server_enabled": True, "server_port": port,
            "auth_required": True, "server_password": password, "alerts_enabled": False,
        }))
        script = ('export HOME="$1" XDG_CONFIG_HOME="$1/config" XDG_DATA_HOME="$1/data" '
                  'XDG_CACHE_HOME="$1/cache" XDG_RUNTIME_DIR="$1/runtime" PULSE_SERVER="unix:$1/runtime/no-pulse" '
                  'ALSA_CONFIG_PATH=/dev/null VST_PATH="$1/plugins" QT_QPA_PLATFORM=xcb XDG_SESSION_TYPE=x11 LIBGL_ALWAYS_SOFTWARE=1; '
                  'exec obs --multi --disable-updater --only-bundled-plugins --disable-missing-files-check')
        command = ["xvfb-run", "-a", "flatpak", "run", "--nofilesystem=host", "--nosocket=pulseaudio",
                   "--nosocket=wayland", "--socket=x11",
                   "--nofilesystem=xdg-run/pipewire-0", "--nodevice=all", "--device=dri",
                   f"--filesystem={root}", "--command=sh", "com.obsproject.Studio",
                   "-c", script, "newsrs-test", str(root)]
        log = root / "obs.log"
        with log.open("w+") as output:
            process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                for _ in range(150):
                    if process.poll() is not None:
                        break
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            break
                    except OSError:
                        time.sleep(0.2)
                else:
                    print("OBS Flatpak did not open its test WebSocket", file=sys.stderr)
                    return 1
                if process.poll() is not None:
                    output.flush()
                    print("\n".join(log.read_text(errors="replace").splitlines()[-30:]), file=sys.stderr)
                    return 1
                config = {"port": port, "password": password}
                if test_plugin:
                    config["test_vst_path"] = str(test_plugin)
                result = subprocess.run([sys.executable, str(client)],
                                        input=json.dumps(config),
                                        capture_output=True, text=True, timeout=15)
                print(result.stdout.strip())
                if result.stderr:
                    print(result.stderr.strip(), file=sys.stderr)
                output.flush()
                if "Started recording from" in log.read_text(errors="replace"):
                    print("Unexpected audio capture in isolated OBS", file=sys.stderr)
                    return 1
                if test_plugin and result.returncode == 0:
                    processes = subprocess.check_output(["ps", "-eo", "pid=,pgid="], text=True)
                    mapped = False
                    for line in processes.splitlines():
                        pid, group = (int(value) for value in line.split())
                        if group != process.pid:
                            continue
                        try:
                            mapped |= str(test_plugin) in Path(f"/proc/{pid}/maps").read_text()
                        except (OSError, ProcessLookupError):
                            pass
                    print(json.dumps({"vst_library_mapped_in_test_process": mapped}))
                    if not mapped:
                        return 1
                return result.returncode
            finally:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                # xvfb-run can exit before OBS and its children finish flushing files.
                for _ in range(50):
                    try:
                        os.killpg(process.pid, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.1)
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    time.sleep(0.2)


if __name__ == "__main__":
    sys.exit(main())
