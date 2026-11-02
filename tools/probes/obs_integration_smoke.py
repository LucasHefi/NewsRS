#!/usr/bin/env python3
"""Launch a disposable host OBS and query it from host and an installed Flatpak.

No user OBS configuration, stream credentials, sources, or output are modified.
Requires OBS, Xvfb, Flatpak and the existing com.obsproject.Studio installation.
"""
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time


def main():
    directory = Path(__file__).resolve().parent
    client = directory / "obs_websocket_probe.py"
    with tempfile.TemporaryDirectory(prefix="newsrs-obs-") as tmp:
        root = Path(tmp)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        password = secrets.token_urlsafe(32)
        config_dir = root / "config/obs-studio/plugin_config/obs-websocket"
        config_dir.mkdir(parents=True)
        (config_dir / "config.json").write_text(json.dumps({
            "first_load": False, "server_enabled": True, "server_port": port,
            "auth_required": True, "server_password": password, "alerts_enabled": False,
        }))
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        env = os.environ.copy()
        env.pop("WAYLAND_DISPLAY", None)
        env.update(HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
                   XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
                   XDG_RUNTIME_DIR=str(runtime), PULSE_SERVER=f"unix:{runtime / 'no-pulse'}",
                   ALSA_CONFIG_PATH="/dev/null", QT_QPA_PLATFORM="xcb", XDG_SESSION_TYPE="x11",
                   LIBGL_ALWAYS_SOFTWARE="1")
        log = root / "obs.log"
        with log.open("w+") as output:
            process = subprocess.Popen(["xvfb-run", "-a", "obs", "--multi", "--disable-updater",
                                        "--only-bundled-plugins", "--disable-missing-files-check"],
                                       env=env, stdout=output, stderr=subprocess.STDOUT,
                                       start_new_session=True)
            try:
                ready = False
                for _ in range(150):
                    if process.poll() is not None:
                        break
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            ready = True
                        break
                    except OSError:
                        time.sleep(0.2)
                if not ready:
                    output.flush()
                    print("OBS did not open its test WebSocket; last log lines:", file=sys.stderr)
                    print("\n".join(log.read_text(errors="replace").splitlines()[-30:]), file=sys.stderr)
                    return 1
                data = json.dumps({"port": port, "password": password})
                commands = {
                    "host": [sys.executable, str(client)],
                    "flatpak": ["flatpak", "run", "--nofilesystem=host", f"--filesystem={directory}:ro",
                                "--command=python3", "com.obsproject.Studio", str(client)],
                }
                failed = False
                for label, command in commands.items():
                    result = subprocess.run(command, input=data, capture_output=True, text=True, timeout=15)
                    print(json.dumps({"environment": label, "exit_code": result.returncode,
                                      "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}))
                    failed |= result.returncode != 0
                output.flush()
                if "Started recording from" in log.read_text(errors="replace"):
                    print("Unexpected audio capture in isolated OBS", file=sys.stderr)
                    failed = True
                return int(failed)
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
