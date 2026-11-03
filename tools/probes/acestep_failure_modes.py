#!/usr/bin/env python3
"""Offline ACE-Step OOM/cancellation experiment with private synthetic output.

The OOM trial limits only the test process's PyTorch allocator. The cancellation
trial stops only the explicitly spawned sandbox process group after observing its
own model process on the GPU. Neither trial controls NewsRS or other programs.
"""
import argparse
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parents[2]
SPIKES = ROOT / 'data/spikes'
RUNNER = ROOT / 'tools/probes/acestep_sandbox.sh'


@contextmanager
def termination_guard():
    previous = signal.getsignal(signal.SIGTERM)
    def terminate(_number, _frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def query_gpu():
    result = subprocess.run(['nvidia-smi', '--id=0', '--query-gpu=name,memory.total,memory.free',
                             '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=5, check=True)
    rows = result.stdout.strip().splitlines()
    if len(rows) != 1:
        raise RuntimeError('Cannot establish one GPU target')
    name, total, free = [part.strip() for part in rows[0].split(',')]
    if name != 'NVIDIA GeForce RTX 3070' or int(total) != 8192:
        raise RuntimeError('Unexpected GPU target')
    return int(free)


def gpu_processes():
    result = subprocess.run(['nvidia-smi', '--id=0', '--query-compute-apps=pid,used_gpu_memory',
                             '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=5, check=True)
    items = []
    for line in result.stdout.splitlines():
        match = re.fullmatch(r'\s*(\d+)\s*,\s*(\d+)\s*', line)
        if not match:
            raise RuntimeError('Cannot verify GPU process list')
        items.append((int(match[1]), int(match[2])))
    return items


def process_identity(pid):
    """Linux /proc start ticks distinguish a process from a reused PID."""
    try:
        stat = (Path('/proc') / str(pid) / 'stat').read_text()
        rest = stat[stat.rfind(')') + 2:].split()
        cmdline = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
        return int(rest[1]), int(rest[19]), rest[0], cmdline
    except (OSError, ValueError, IndexError):
        return None


def descends_from(pid, ancestor):
    seen = set()
    while pid > 1 and pid not in seen:
        if pid == ancestor:
            return True
        seen.add(pid)
        identity = process_identity(pid)
        if identity is None:
            return False
        pid = identity[0]
    return False


def model_on_gpu(ancestor):
    for pid, memory in gpu_processes():
        info = process_identity(pid)
        if (info is not None and info[2] != 'Z' and info[3] and b'/probe.py' in info[3]
                and Path(os.fsdecode(info[3][0])).name.startswith('python')
                and descends_from(pid, ancestor)):
            return pid, info[1], memory
    return None


def signal_model(pid, start_ticks, ancestor, signum):
    """Pin and signal only the verified descendant, even if a PID is reused."""
    fd = os.pidfd_open(pid)
    try:
        info = process_identity(pid)
        if (info is None or info[1] != start_ticks or info[2] == 'Z' or not info[3]
                or b'/probe.py' not in info[3] or not Path(os.fsdecode(info[3][0])).name.startswith('python')
                or not descends_from(pid, ancestor)):
            raise RuntimeError('Model process identity changed before signal')
        signal.pidfd_send_signal(fd, signum)
        return fd
    except BaseException:
        os.close(fd)
        raise


def descendant_models(ancestor):
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        pid = int(entry.name)
        info = process_identity(pid)
        if (info is not None and info[2] != 'Z' and info[3] and b'/probe.py' in info[3]
                and Path(os.fsdecode(info[3][0])).name.startswith('python')
                and descends_from(pid, ancestor)):
            yield pid, info[1]


def stop_group(process):
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)


def launch(upstream, output, mode, logfile):
    return subprocess.Popen(['bash', str(RUNNER), str(upstream), str(output), mode],
                            stdin=subprocess.DEVNULL, stdout=logfile, stderr=subprocess.STDOUT,
                            start_new_session=True, close_fds=True)


def read_state(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def diffusion_started(path):
    try:
        with path.open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - 1024 * 1024))
            return b'DiT diffusion via PyTorch (cuda)' in stream.read(1024 * 1024)
    except OSError:
        return False


def run(upstream, output):
    initial_free = query_gpu()
    if initial_free < 6200:
        raise RuntimeError('GPU has less than 6200 MiB free; test was not started')
    output.mkdir(mode=0o700)
    outcome = {'gpu_free_before_mib': initial_free}
    process = None
    model_fd = None
    model_stopped = False
    try:
        with (output / 'oom-host.log').open('w', encoding='utf-8') as logfile:
            process = launch(upstream, output / 'oom', 'oom', logfile)
            try:
                code = process.wait(timeout=300)
            except subprocess.TimeoutExpired:
                raise RuntimeError('OOM experiment exceeded its limit') from None
            state = read_state(output / 'oom/failure-state.json')
            if (code == 0 or state.get('phase') != 'failed' or state.get('oom') is not True
                    or list((output / 'oom').rglob('*.wav'))):
                raise RuntimeError('OOM was not positively verified; inspect the private logs')
            outcome['oom'] = {'exit_code': code, 'state': state, 'wav_count': 0}
            process = None
        free = query_gpu()
        if free < 6200:
            raise RuntimeError('GPU free memory fell below 6200 MiB; cancellation test not started')
        with (output / 'cancel-host.log').open('w', encoding='utf-8') as logfile:
            process = launch(upstream, output / 'cancel', 'cancel', logfile)
            deadline = time.monotonic() + 300
            observed = None
            while time.monotonic() < deadline and process.poll() is None:
                state = read_state(output / 'cancel/failure-state.json')
                if (state.get('phase') == 'generating' and
                        diffusion_started(output / 'cancel/run.log')):
                    candidate = model_on_gpu(process.pid)
                    if candidate and candidate[2] >= 2500:
                        observed = (candidate, state, time.monotonic())
                        break
                time.sleep(.2)
            if observed is None:
                raise RuntimeError('Did not observe this live model with at least 2500 MiB during DiT diffusion')
            (pid, start_ticks, memory), state, observed_time = observed
            model_fd = signal_model(pid, start_ticks, process.pid, signal.SIGTERM)
            signalled_time = time.monotonic()
            stop_group(process)
            code = process.returncode
            process = None
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                info = process_identity(pid)
                listed = any(current == pid for current, _ in gpu_processes())
                if (info is None or info[1] != start_ticks or info[2] == 'Z') and not listed:
                    model_stopped = True
                    break
                time.sleep(.2)
            else:
                raise RuntimeError('Model process or its GPU allocation remained after cancellation')
            if code == 0 or list((output / 'cancel').rglob('*.wav')):
                raise RuntimeError('Cancellation did not stop before a completed WAV')
            outcome['cancel'] = {'exit_code':code, 'generation_marker':state,
                'observed_monotonic':observed_time, 'gpu_pid':pid, 'pid_start_ticks':start_ticks,
                'model_sigterm_monotonic':signalled_time, 'signal_method':'verified-pidfd',
                'diffusion_log_marker_observed':True,
                'gpu_memory_mib':memory, 'same_process_gone_and_gpu_released':True, 'wav_count':0}
        outcome['gpu_free_after_mib'] = query_gpu()
        outcome['ok'] = True
        (output / 'result.json').write_text(json.dumps(outcome, ensure_ascii=False, indent=2)+'\n')
        return outcome
    finally:
        cleanup_fds = []
        if process is not None and process.poll() is None:
            for pid, ticks in descendant_models(process.pid):
                try:
                    cleanup_fds.append(signal_model(pid, ticks, process.pid, signal.SIGTERM))
                except (OSError, RuntimeError):
                    pass
            stop_group(process)
        for fd in cleanup_fds:
            try:
                if not select.select([fd], [], [], 3)[0]:
                    try:
                        signal.pidfd_send_signal(fd, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            finally:
                os.close(fd)
        if model_fd is not None:
            if not model_stopped:
                try:
                    signal.pidfd_send_signal(model_fd, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            os.close(model_fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-failures', action='store_true')
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not args.run_synthetic_failures:
        parser.error('Explicit synthetic failure-test opt-in required')
    if not sys.platform.startswith('linux') or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        parser.error('Linux with pidfd process signalling is required')
    upstream = args.upstream.resolve(strict=True)
    output = args.output.absolute()
    if (output.exists() or output.is_symlink() or not output.parent.is_dir()
            or not output.parent.resolve().is_relative_to(SPIKES.resolve())
            or output.resolve().is_relative_to(upstream)):
        parser.error('Output must be a new directory inside data/spikes, outside the engine')
    with termination_guard():
        print(json.dumps(run(upstream, output), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
