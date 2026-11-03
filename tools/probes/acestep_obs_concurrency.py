#!/usr/bin/env python3
"""Measure offline ACE-Step while a separately guarded OBS records NVENC.

The test writes only synthetic music into a new output directory. OBS uses
its own temporary profile, private network and synthetic image. This does not
start a stream, attach physical audio, or change the user's OBS settings.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import wave

from obs_deb_yue_concurrency import is_descendant, processes

ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / 'tools/probes/obs_nvenc_isolation.py'
ACE = ROOT / 'tools/probes/acestep_sandbox.sh'


def process_start(pid):
    """Linux process start ticks distinguish a recycled PID from our child."""
    try:
        value = (Path('/proc') / str(pid) / 'stat').read_text()
        return int(value[value.rfind(')') + 2:].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def owned_python(pid, ancestor, table):
    if not is_descendant(pid, ancestor, table):
        return False
    try:
        args = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
        return bool(args and Path(os.fsdecode(args[0])).name.startswith('python') and b'/probe.py' in args)
    except OSError:
        return False


def measured_overlap(samples, runs, recording_start, recording_end):
    """Retain only simultaneous, owned observations inside a completed 45 s run."""
    result = []
    for sample in samples:
        stamp = sample['time']
        if not (recording_start <= stamp <= recording_end and sample['encoder']
                and sample['ace_gpu_bytes'] is not None):
            continue
        for run in runs:
            if run['run'] > 0 and run['start_monotonic'] <= stamp <= run['end_monotonic']:
                result.append({'time': stamp, 'run': run['run'], 'ace_gpu_bytes': sample['ace_gpu_bytes'],
                               'codecs': sample['codecs']})
                break
    return result


@contextmanager
def termination_guard():
    """Let SIGTERM run the same child cleanup as a normal interruption."""
    previous = signal.getsignal(signal.SIGTERM)
    def terminate(_signum, _frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def stop(process):
    if process is None or process.poll() is not None:
        return
    try: os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError: return
    try: process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try: os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-concurrency', action='store_true')
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not args.run_synthetic_concurrency:
        parser.error('Explicit synthetic concurrency test option is required.')
    upstream = args.upstream.resolve(strict=True)
    output = args.output.absolute()
    if (output.exists() or output.is_symlink() or not output.parent.is_dir()
            or not output.parent.resolve().is_relative_to(ROOT / 'data' / 'spikes')
            or output.resolve().is_relative_to(upstream)):
        parser.error('Output must be a new directory below the project spike directory, outside the engine.')
    try: import pynvml
    except ImportError: parser.error('Optional pynvml test dependency is missing.')
    control = subprocess.run([sys.executable, str(OBS), '--negative-control'], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=True)
    if json.loads(control.stdout).get('negative_control_pass') is not True:
        raise RuntimeError('Isolation negative control failed; neither test was started.')
    pynvml.nvmlInit()
    music = obs = None
    samples = []
    with termination_guard(), tempfile.TemporaryFile(mode='w+t') as music_output, tempfile.TemporaryFile(mode='w+t') as obs_output:
        try:
            gpu = pynvml.nvmlDeviceGetHandleByIndex(0)
            free_before = pynvml.nvmlDeviceGetMemoryInfo(gpu).free
            if free_before < 6200 * 1024 * 1024:
                raise RuntimeError('Not enough currently free GPU memory for the synthetic test.')
            music = subprocess.Popen(['bash', str(ACE), str(upstream), str(output)], stdin=subprocess.DEVNULL,
                stdout=music_output, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline and music.poll() is None:
                try:
                    state = json.loads((output / 'state.json').read_text())
                    if state.get('phase') == 'generating' and state.get('run') == 1:
                        break
                except (OSError, ValueError): pass
                time.sleep(.1)
            else: raise RuntimeError('ACE-Step did not enter its first measured run.')
            obs = subprocess.Popen([sys.executable, str(OBS), '--run-synthetic-nvenc'], stdin=subprocess.DEVNULL,
                stdout=obs_output, stderr=subprocess.PIPE, start_new_session=True, close_fds=True, text=True)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline and (music.poll() is None or obs.poll() is None):
                now = time.monotonic(); table = processes()
                own_obs = {pid: process_start(pid) for pid, (_, name) in table.items()
                           if name == 'obs' and is_descendant(pid, obs.pid, table)}
                own_music = {pid: process_start(pid) for pid in table if owned_python(pid, music.pid, table)}
                encoder = [int(s.codecType) for s in pynvml.nvmlDeviceGetEncoderSessions(gpu)
                           if s.pid in own_obs and own_obs[s.pid] is not None and process_start(s.pid) == own_obs[s.pid]
                           and s.hResolution == 640 and s.vResolution == 360]
                gpu_processes = (list(pynvml.nvmlDeviceGetComputeRunningProcesses(gpu))
                                 + list(pynvml.nvmlDeviceGetGraphicsRunningProcesses(gpu)))
                memory = [int(p.usedGpuMemory) for p in gpu_processes if p.pid in own_music and own_music[p.pid] is not None
                          and process_start(p.pid) == own_music[p.pid]
                          and isinstance(p.usedGpuMemory, int) and 0 < p.usedGpuMemory < 2**63]
                if encoder or memory:
                    samples.append({'time': now, 'encoder': bool(encoder), 'codecs': sorted(set(encoder)),
                                    'ace_gpu_bytes': max(memory, default=None)})
                time.sleep(.2)
            if music.poll() is None or obs.poll() is None: raise RuntimeError('Synthetic concurrency timed out.')
            if music.returncode != 0 or obs.returncode != 0:
                raise RuntimeError('ACE-Step or isolated OBS failed; preserve the output for inspection.')
            obs_output.seek(0); obs_result = json.load(obs_output)
            metrics = json.loads((output / 'metrics.json').read_text())
            runs = metrics.get('runs', [])
            if (len(runs) != 4 or not all(run.get('success') is True for run in runs)
                    or metrics.get('actual_quantization') != 'int8_weight_only'):
                raise RuntimeError('ACE-Step did not finish all expected runs.')
            recording = obs_result.get('test', {}).get('recording', {})
            start, end = recording.get('active_initial_monotonic', 0), recording.get('active_later_monotonic', 0)
            overlap = measured_overlap(samples, runs, start, end)
            audio = []
            for run in runs[1:]:
                files = run.get('files', [])
                if len(files) != 1 or not files[0].startswith('/output/'):
                    raise RuntimeError('Unexpected synthetic audio output.')
                file = (output / files[0][len('/output/'):]).resolve(strict=True)
                if not file.is_relative_to(output.resolve()) or not file.is_file() or file.stat().st_size > 16 * 1024 * 1024:
                    raise RuntimeError('Unsafe output path.')
                with wave.open(str(file), 'rb') as wav:
                    info = {'frames': wav.getnframes(), 'sample_rate': wav.getframerate(), 'channels': wav.getnchannels(),
                            'sample_width': wav.getsampwidth()}
                if (info['frames'], info['sample_rate'], info['channels'], info['sample_width']) != (2160000, 48000, 2, 2):
                    raise RuntimeError('Unexpected synthetic audio format or length.')
                info.update({'run': run['run'], 'sha256': hashlib.sha256(file.read_bytes()).hexdigest(),
                             'inference_seconds': run['seconds'], 'torch_peak_allocated_mib': run['peak_torch_allocated_mib'],
                             'process_peak_rss_mib': run['process_peak_rss_mib']})
                audio.append(info)
            if not overlap or not obs_result.get('isolation_pass') or not obs_result.get('test', {}).get('ok'):
                raise RuntimeError('Simultaneous owned NVENC and ACE-Step inference were not confirmed.')
            print(json.dumps({'ok': True, 'free_gpu_bytes_before': free_before, 'output_directory': str(output),
                'synthetic_audio': audio, 'initialization_seconds': metrics['initialization_seconds'],
                'owned_nvenc_and_ace_memory_samples_during_inference': len(overlap),
                'sample_interval_seconds': .2, 'ace_gpu_bytes_max_sampled': max(s['ace_gpu_bytes'] for s in overlap),
                'overlap_observations': overlap,
                'measured_run_intervals': [{'run': run['run'], 'start_monotonic': run['start_monotonic'],
                                            'end_monotonic': run['end_monotonic']} for run in runs],
                'nvenc_codecs': sorted({codec for s in overlap for codec in s['codecs']}),
                'recording_observed_seconds': round(end-start, 3), 'obs': obs_result,
                'ace_pid_verified_by_probe_argument': True, 'child_pid_start_times_checked': True,
                'other_process_details_retained': False, 'system_configuration_changed': False}, ensure_ascii=False, indent=2))
            return 0
        finally:
            stop(obs); stop(music); pynvml.nvmlShutdown()


if __name__ == '__main__':
    sys.exit(main())
