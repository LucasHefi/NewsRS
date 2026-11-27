#!/usr/bin/env python3
"""Record synthetic packaged desktop playback in an isolated OBS session."""
import argparse
import json
import math
from array import array
from pathlib import Path
import socket
import subprocess
import tempfile
import shutil

ROOT = Path(__file__).resolve().parents[2]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-disposable-obs', action='store_true')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--ffmpeg', type=Path, required=True)
    parser.add_argument('--web-player', action='store_true', help='Use packaged web UI in isolated Chromium instead of WebKitGTK')
    parser.add_argument('--sample-ms', type=int, default=3000)
    args = parser.parse_args()
    if not args.run_disposable_obs: parser.error('Explicit isolated OBS test required')
    if not 3000 <= args.sample_ms <= 10000: parser.error('Sample duration must be 3000–10000 ms')
    package = args.package_root.resolve(strict=True)
    if not package.is_relative_to(Path(tempfile.gettempdir()).resolve()): parser.error('Package must be extracted into a temporary directory')
    if not (package/'usr/lib/newsrs-desktop/newsrs-window').is_file(): parser.error('Missing desktop window')
    with tempfile.TemporaryDirectory(prefix='newsrs-obs-player-') as directory, socket.socket() as listener:
        out = Path(directory); listener.bind(('127.0.0.1', 0)); listener.listen()
        cmd = ['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
               '--ro-bind','/usr','/usr','--ro-bind','/etc','/etc','--symlink','usr/bin','/bin',
               '--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev',
               '--tmpfs','/tmp','--tmpfs','/home','--tmpfs','/var','--tmpfs','/run','--dir','/work',
               '--dir','/work/home','--dir','/work/project','--dir','/work/project/frontend','--dir','/work/project/tools',
               '--ro-bind',str(ROOT/'backend'),'/work/project/backend','--ro-bind',str(ROOT/'.venv'),'/work/project/.venv',
               '--ro-bind',str(ROOT/'tools/probes'),'/work/project/tools/probes',
               '--ro-bind','/opt/google/chrome','/opt/google/chrome',
               '--ro-bind','/home/jolanda/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules','/work/node_modules',
               '--ro-bind',str(package),'/work/package','--ro-bind',str(package/'usr/share/newsrs-desktop/web'),'/work/project/frontend/dist',
               '--bind',str(out),'/work/output','--clearenv','--setenv','PATH','/usr/bin','--setenv','HOME','/work/home',
               '--setenv','LIBGL_ALWAYS_SOFTWARE','1','--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa',
               '--setenv','NODE_PATH','/work/node_modules',
               '--setenv','__EGL_VENDOR_LIBRARY_FILENAMES','/usr/share/glvnd/egl_vendor.d/50_mesa.json',
               '/usr/bin/dbus-run-session','--','/work/project/.venv/bin/python',
               '/work/project/tools/probes/obs_desktop_audio_worker.py',str(listener.getsockname()[1]), *(['--web-player','--sample-ms',str(args.sample_ms)] if args.web_player else [])]
        result = subprocess.run(cmd, text=True, capture_output=True, timeout=100)
        if result.returncode:
            if (out/'failure.png').exists(): shutil.copyfile(out/'failure.png', Path(tempfile.gettempdir())/'newsrs-obs-player-failure.png')
            raise RuntimeError('Isolated worker failed: ' + result.stderr[-10000:])
        data = json.loads(result.stdout.strip().splitlines()[-1])
        recording = out/'recording.mkv'
        if not data.get('ok') or not recording.is_file(): raise RuntimeError('Recording was not produced')
        decoded = subprocess.run([str(args.ffmpeg),'-v','error','-i',str(recording),'-f','s16le','-ac','1','-ar','48000','-'],
                                 stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30,check=True).stdout
        samples = array('h'); samples.frombytes(decoded)
        if len(samples) < 48000*4: raise RuntimeError('Recorded audio is too short')
        measurements = []
        for offset in range(0, len(samples)-47999, 48000):
            block = samples[offset:offset+48000]
            rms = math.sqrt(sum(value*value for value in block)/len(block))
            def magnitude(freq):
                sine = sum(value*math.sin(math.tau*freq*i/48000) for i,value in enumerate(block))
                cosine = sum(value*math.cos(math.tau*freq*i/48000) for i,value in enumerate(block))
                return math.hypot(sine, cosine)
            ratio = magnitude(1000)/max(1, magnitude(900), magnitude(1100))
            measurements.append({'rms':round(rms,1),'tone_ratio':round(ratio,1)})
        valid = [m for m in measurements if m['rms']>100 and m['tone_ratio']>3]
        if len(valid) < 3:
            if (out/'playback.png').exists(): shutil.copyfile(out/'playback.png', Path(tempfile.gettempdir())/'newsrs-obs-player-playback.png')
            raise RuntimeError('OBS recording did not contain the expected synthetic tone: '+str(measurements)+'; worker: '+str(data))
        # Ignore silence before playback and after it stops. Inspect the interior
        # of the recorded tone in 100 ms windows, including the quiet portions
        # of this known synthetic signal. This detects long gaps only; it is not
        # a substitute for listening or for sub-window glitch measurements.
        block_size = 4800
        rms_100ms = [math.sqrt(sum(value * value for value in samples[offset:offset + block_size]) / block_size)
                     for offset in range(0, len(samples) - block_size + 1, block_size)]
        sounding = [i for i, rms in enumerate(rms_100ms) if rms > 100]
        silent_interior = sum(rms < 50 for rms in rms_100ms[sounding[0]:sounding[-1] + 1])
        print(json.dumps({**data,'decoded_seconds':round(len(samples)/48000,2),'one_second_windows':measurements,
                          'tone_windows':len(valid),'silent_interior_100ms_windows':silent_interior,
                          'recorded_path':'private temporary storage, removed after test'}))

if __name__ == '__main__': main()
