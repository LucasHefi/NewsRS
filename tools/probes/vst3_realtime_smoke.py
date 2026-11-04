#!/usr/bin/env python3
"""Opt-in synthetic, paced VST3 protocol test without audio devices or OBS."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import signal
import struct
import subprocess
import tempfile
import time

from newsrs.vst3_process import IsolatedVst3Process, Vst3Error, isolation_negative_control, scan_vst3_parameters
from newsrs.vst3_live_pcm import Vst3LivePCM

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'backend/tests/fixtures/vst3_delay_fixture.cpp'
FIXED = '4E5253544553544C4154454E43593031'
CHANGING = '4E5253544553544C4154454E43593032'
EXCESSIVE = '4E5253544553544C4154454E43593033'
LSP = '647370206B31732020202020756E7363'
GAIN = 536350147
BLOCK = 512
PERIOD = BLOCK / 48000


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def paced_effect(host, plugin, value, *, blocks=563):
    """Measure individual calls and deadlines; this is not a realtime guarantee."""
    input_energy = output_energy = difference_energy = 0.0
    projections = [[0.0, 0.0] for _ in range(4)]
    peak = 0.0
    over_full_scale = 0
    late = 0
    worst_lateness = 0.0
    longest_call = 0.0
    with IsolatedVst3Process(host, plugin, LSP, realtime=True, block_timeout=.1,
                             parameters=[{'id': GAIN, 'value': value}]) as effect:
        latency = effect.latency_frames
        start = time.monotonic()
        for block in range(blocks):
            deadline = start + block * PERIOD
            time.sleep(max(0, deadline - time.monotonic()))
            values = []
            for i in range(BLOCK):
                n = block * BLOCK + i
                values.extend((.7 * math.sin(2 * math.pi * 440 * n / 48000),
                               .7 * math.sin(2 * math.pi * 660 * n / 48000)))
            data = struct.pack('<' + 'f' * len(values), *values)
            call_started = time.monotonic()
            result = effect.process_block(data)
            end = time.monotonic()
            longest_call = max(longest_call, end - call_started)
            behind = max(0.0, end - (deadline + PERIOD))
            if behind:
                late += 1
                worst_lateness = max(worst_lateness, behind)
            output = struct.unpack('<' + 'f' * len(values), result)
            for i in range(BLOCK):
                n = block * BLOCK + i
                for channel in (0, 1):
                    original, sample = values[2*i+channel], output[2*i+channel]
                    input_energy += original * original
                    output_energy += sample * sample
                    difference_energy += (sample-original) ** 2
                    peak = max(peak, abs(sample))
                    if abs(sample) > 1:
                        over_full_scale += 1
                    for frequency_index, frequency in enumerate((440, 660)):
                        angle = 2 * math.pi * frequency * n / 48000
                        pair = projections[channel*2+frequency_index]
                        pair[0] += sample * math.cos(angle); pair[1] += sample * math.sin(angle)
    if not output_energy or not difference_energy or peak == 0:
        raise RuntimeError('VST3 effect did not produce a changed finite stereo signal.')
    magnitude = [math.hypot(*pair) for pair in projections]
    if magnitude[0] <= magnitude[1] or magnitude[3] <= magnitude[2]:
        raise RuntimeError('Stereo channels did not retain their expected tones.')
    return {'frames': blocks * BLOCK, 'sample_rate_hz': 48000, 'gain_parameter': value,
            'input_energy': round(input_energy, 5), 'output_energy': round(output_energy, 5),
            'difference_energy': round(difference_energy, 5), 'output_peak': round(peak, 6),
            'samples_over_full_scale': over_full_scale,
            'left_own_to_other': round(magnitude[0] / max(magnitude[1], 1e-12), 3),
            'right_own_to_other': round(magnitude[3] / max(magnitude[2], 1e-12), 3),
            'plugin_reported_latency_frames': latency, 'blocks_late': late,
            'max_lateness_ms': round(worst_lateness * 1000, 3),
            'longest_host_call_ms': round(longest_call * 1000, 3)}


def paced_pcm(host, plugin, *, chunks=30):
    """Exercise the same 100 ms stereo PCM chunk size as the live bridge."""
    clipped = 0
    saturated = 0
    changed = False
    longest = 0.0
    late = 0
    with Vst3LivePCM(host, plugin, LSP, parameters=[{'id': GAIN, 'value': .6}]) as effect:
        start = time.monotonic()
        for chunk in range(chunks):
            deadline = start + chunk * .1
            time.sleep(max(0, deadline - time.monotonic()))
            samples = []
            for i in range(4800):
                n = chunk * 4800 + i
                samples.extend((round(.7*32767*math.sin(2*math.pi*440*n/48000)),
                                round(.7*32767*math.sin(2*math.pi*660*n/48000))))
            pcm = struct.pack('<' + 'h' * len(samples), *samples)
            before = time.monotonic()
            output = effect.process(pcm)
            end = time.monotonic()
            longest = max(longest, end-before)
            late += end > deadline + .1
            if len(output) != len(pcm):
                raise RuntimeError('PCM adapter changed the number of audio frames.')
            changed |= output != pcm
            saturated += sum(value in (-32768, 32767) for (value,) in struct.iter_unpack('<h', output))
        clipped = effect.clipped_samples
        latency = effect.latency_frames
    if not changed or not clipped or saturated < clipped:
        raise RuntimeError('PCM adapter did not report the expected saturation.')
    return {'frames': chunks*4800, 'sample_rate_hz': 48000, 'chunk_frames': 4800,
            'plugin_reported_latency_frames': latency, 'clipped_samples': clipped,
            'saturated_samples': saturated, 'chunks_late': late,
            'longest_adapter_call_ms': round(longest*1000, 3)}


def stalled_plugin(host, plugin):
    """Pause only pidfd-pinned children of this test and verify their cleanup."""
    with IsolatedVst3Process(host, plugin, LSP, realtime=True, block_timeout=.07) as effect:
        process = effect.process
        if process is None or process.poll() is not None:
            raise RuntimeError('The isolated test process is unavailable.')
        from vst3_offline_smoke import owned_child_pidfds
        handles = owned_child_pidfds(process)
        handles.append(os.pidfd_open(process.pid))
        try:
            for handle in handles:
                signal.pidfd_send_signal(handle, signal.SIGSTOP)
            started = time.monotonic()
            try:
                effect.process_block(bytes(512 * 8))
            except Vst3Error:
                elapsed = time.monotonic() - started
            else:
                raise RuntimeError('Stopped VST3 process unexpectedly produced a block.')
        finally:
            if effect.process is not None:
                for handle in handles:
                    try: signal.pidfd_send_signal(handle, signal.SIGCONT)
                    except ProcessLookupError: pass
        deadline = time.monotonic() + 5
        pending = set(handles)
        while pending and time.monotonic() < deadline:
            readable, _, _ = select.select(list(pending), [], [], max(0, deadline-time.monotonic()))
            pending.difference_update(readable)
        if pending:
            for handle in pending:
                try: signal.pidfd_send_signal(handle, signal.SIGKILL)
                except ProcessLookupError: pass
            for handle in handles: os.close(handle)
            raise RuntimeError('An owned VST3 child remained after timeout; test cleanup sent SIGKILL.')
        for handle in handles: os.close(handle)
        process.wait(timeout=5)
        if effect.process is not None or elapsed > 1.5:
            raise RuntimeError('Stalled VST3 process was not stopped promptly.')
        return {'block_timeout_seconds': .07, 'error_return_seconds': round(elapsed, 4),
                'owned_processes_exited': True, 'no_partial_block_returned': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-vst3', action='store_true')
    parser.add_argument('--sdk-dir', type=Path, required=True)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--host-sha256', required=True)
    parser.add_argument('--plugin', type=Path, required=True)
    parser.add_argument('--plugin-sha256', required=True)
    args = parser.parse_args()
    if not args.run_synthetic_vst3:
        parser.error('Explicit --run-synthetic-vst3 is required.')
    host, plugin, sdk = (path.resolve(strict=True) for path in (args.host, args.plugin, args.sdk_dir))
    binary = plugin / 'Contents/x86_64-linux' / (plugin.stem + '.so')
    for path, expected in ((host, args.host_sha256), (binary, args.plugin_sha256)):
        if not re.fullmatch('[0-9a-f]{64}', expected) or sha(path) != expected:
            parser.error('Host or plugin hash does not match.')
    sdk_files = ('pluginterfaces/base/funknown.cpp', 'pluginterfaces/base/coreiids.cpp',
                 'public.sdk/source/vst/vstinitiids.cpp')
    if not all((sdk / name).is_file() for name in sdk_files):
        parser.error('Supplied VST3 SDK is incomplete.')
    if not isolation_negative_control(host, plugin, '--realtime=' + LSP):
        raise RuntimeError('Isolation negative controls failed.')
    metadata = scan_vst3_parameters(host, plugin, LSP)
    if not any(item['id'] == GAIN and item['editable'] and item['steps'] == 0 for item in metadata):
        raise RuntimeError('Expected editable gain parameter was not found.')
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-realtime-fixture-') as directory:
        fake = Path(directory) / 'RealtimeFixture.vst3'
        fake_binary = fake / 'Contents/x86_64-linux/RealtimeFixture.so'
        fake_binary.parent.mkdir(parents=True)
        subprocess.run(['/usr/bin/g++', '-std=c++17', '-O2', '-g0', '-fPIC', '-shared',
                        '-DNEWSRS_TEST_REALTIME_ONLY', '-I', str(sdk), str(SOURCE),
                        *(str(sdk / name) for name in sdk_files), '-o', str(fake_binary)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=120)
        try:
            with IsolatedVst3Process(host, fake, FIXED):
                raise RuntimeError('Realtime-only fixture unexpectedly accepted offline mode.')
        except Vst3Error:
            pass
        samples = struct.pack('<' + 'f' * 2048, *([.25, -.5] * 1024))
        with IsolatedVst3Process(host, fake, FIXED, realtime=True) as effect:
            if effect.latency_frames != 513:
                raise RuntimeError('Synthetic latency was not reported.')
            first = effect.process_block(samples[:4096])
            second = effect.process_block(samples[4096:])
        if first + second != bytes(513 * 8) + samples[:511 * 8]:
            raise RuntimeError('Synthetic realtime output or latency did not match.')
        try:
            with IsolatedVst3Process(host, fake, CHANGING, realtime=True) as effect:
                effect.process_block(samples[:4096])
                raise RuntimeError('Changing realtime latency was accepted.')
        except Vst3Error:
            pass
        try:
            with IsolatedVst3Process(host, fake, EXCESSIVE, realtime=True):
                raise RuntimeError('Excessive realtime latency was accepted.')
        except Vst3Error:
            pass
        fixture_hash = sha(fake_binary)
    low = paced_effect(host, plugin, .3)
    high = paced_effect(host, plugin, .6)
    if abs(low['output_energy'] - high['output_energy']) < .01:
        raise RuntimeError('Changed parameter did not change output energy.')
    print(json.dumps({'ok': True, 'host_sha256': args.host_sha256, 'plugin_binary_sha256': args.plugin_sha256,
                      'fixture_source_sha256': sha(SOURCE), 'fixture_binary_sha256': fixture_hash,
                      'synthetic_realtime_only_accepted': True, 'synthetic_offline_rejected': True,
                      'synthetic_latency_preserved': True, 'changed_latency_rejected': True,
                      'excessive_latency_rejected': True, 'isolation_negative_control_pass': True,
                      'lsp_configured_runs': [low, high], 'lsp_pcm_adapter': paced_pcm(host, plugin),
                      'stalled_owned_lsp_process': stalled_plugin(host, plugin),
                      'system_configuration_changed': False}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
