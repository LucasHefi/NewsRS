#!/usr/bin/env python3
"""Run a supplied YuE measurement while disposable Flatpak OBS records silent video.

The measurement script is local evidence and must write result.json, metrics.csv,
engine.log and song.wav beside itself. The OBS profile and recording are temporary.
"""
import json
import os
from pathlib import Path
import secrets
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time


def stop_group(process):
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


def read_line(stream, timeout):
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        if not selector.select(timeout):
            raise RuntimeError("Timed out waiting for OBS test response")
        return stream.readline()


def main():
    if len(sys.argv) != 2:
        print("Usage: obs_yue_concurrency.py /path/to/measure.py", file=sys.stderr)
        return 2
    measure = Path(sys.argv[1]).resolve(strict=True)
    evidence = measure.parent / "obs-concurrent"
    if evidence.exists():
        raise RuntimeError(f"Evidence directory already exists: {evidence}")
    evidence.mkdir()
    workspace = Path(__file__).resolve().parents[2]
    client = Path(__file__).with_name("obs_websocket_probe.py")
    with tempfile.TemporaryDirectory(prefix="newsrs-obs-concurrent-", dir=workspace) as temporary:
        root = Path(temporary)
        for folder in ("config/obs-studio/plugin_config/obs-websocket", "data", "cache", "runtime", "recordings"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        (root / "runtime").chmod(0o700)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        password = secrets.token_urlsafe(32)
        (root / "config/obs-studio/plugin_config/obs-websocket/config.json").write_text(json.dumps({
            "first_load": False, "server_enabled": True, "server_port": port,
            "auth_required": True, "server_password": password, "alerts_enabled": False,
        }))
        script = ('export HOME="$1" XDG_CONFIG_HOME="$1/config" XDG_DATA_HOME="$1/data" '
                  'XDG_CACHE_HOME="$1/cache" XDG_RUNTIME_DIR="$1/runtime" PULSE_SERVER="unix:$1/runtime/no-pulse" '
                  'ALSA_CONFIG_PATH=/dev/null QT_QPA_PLATFORM=xcb XDG_SESSION_TYPE=x11 LIBGL_ALWAYS_SOFTWARE=1; '
                  'exec obs --multi --disable-updater --only-bundled-plugins --disable-missing-files-check')
        command = ["xvfb-run", "-a", "flatpak", "run", "--nofilesystem=host", "--nosocket=pulseaudio",
                   "--nosocket=wayland", "--socket=x11", "--nofilesystem=xdg-run/pipewire-0",
                   "--nodevice=all", "--device=dri", f"--filesystem={root}", "--command=sh",
                   "com.obsproject.Studio", "-c", script, "newsrs-test", str(root)]
        log = root / "obs.log"
        with log.open("w+") as output:
            obs = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            probe = None
            try:
                ready = False
                for _ in range(150):
                    if obs.poll() is not None:
                        break
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            ready = True
                        break
                    except OSError:
                        time.sleep(0.2)
                if not ready:
                    raise RuntimeError("Isolated OBS WebSocket unavailable")
                probe = subprocess.Popen([sys.executable, str(client)], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                assert probe.stdin and probe.stdout
                probe.stdin.write(json.dumps({"port": port, "password": password,
                                              "test_record_directory": str(root / "recordings")}) + "\n")
                probe.stdin.flush()
                line = read_line(probe.stdout, 30)
                if not line:
                    raise RuntimeError("OBS recording did not start: " + probe.stderr.read())
                status = json.loads(line)
                if not status.get("test_recording_active") or status.get("outputActive"):
                    raise RuntimeError("Unexpected OBS recording or stream state")
                output.flush()
                if "Started recording from" in log.read_text(errors="replace"):
                    raise RuntimeError("Unexpected audio capture; cancelling test")
                print(json.dumps(status), flush=True)
                result = subprocess.run([sys.executable, str(measure)], timeout=630, capture_output=True, text=True)
                (evidence / "measure-stdout.txt").write_text(result.stdout + result.stderr)
                if result.returncode:
                    raise RuntimeError("YuE measurement runner failed")
                measured = json.loads((measure.parent / "result.json").read_text())
                for name in ("result.json", "metrics.csv", "engine.log"):
                    shutil.copy2(measure.parent / name, evidence / name)
                if measured.get("output_exists"):
                    shutil.copy2(measure.parent / "song.wav", evidence / "song.wav")
                probe.stdin.write("stop\n")
                probe.stdin.flush()
                end = json.loads(read_line(probe.stdout, 30))
                if not end.get("recording_stopped") or probe.wait(timeout=15) != 0:
                    raise RuntimeError("Could not confirm stopping OBS recording")
                output.flush()
                log_text = log.read_text(errors="replace")
                if "Started recording from" in log_text:
                    raise RuntimeError("Unexpected audio capture detected")
                (evidence / "obs.log").write_text(log_text)
                recordings = list((root / "recordings").glob("*.mkv"))
                if len(recordings) != 1:
                    raise RuntimeError("Expected one temporary OBS recording")
                recording = recordings[0].resolve(strict=True)
                if not recording.is_relative_to((root / "recordings").resolve()):
                    raise RuntimeError("OBS recording path escaped the temporary directory")
                shutil.copy2(recording, evidence / "obs-test.mkv")
                print(json.dumps({"measurement": measured, "recording_stopped": True,
                                  "obs_log": str(evidence / "obs.log")}), flush=True)
                return 0 if measured.get("exit_code") == 0 and measured.get("output_exists") else 1
            finally:
                if probe and probe.poll() is None:
                    probe.terminate()
                    try:
                        probe.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        probe.kill()
                        probe.wait()
                stop_group(obs)
                output.flush()
                if log.exists():
                    shutil.copy2(log, evidence / "obs.log")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
