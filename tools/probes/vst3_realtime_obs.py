#!/usr/bin/env python3
"""Opt-in local NewsRS -> VST3 test relay -> isolated OBS recording.

The relay is a diagnostic instrument in a private network namespace; it is
not wired into NewsRS or suitable for public streaming.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

import flatpak_obs_hls_smoke as smoke
from vst3_effect_relay import EffectRelay


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-obs', action='store_true')
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--bundle-sha256', required=True)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--host-sha256', required=True)
    parser.add_argument('--plugin', type=Path, required=True)
    parser.add_argument('--plugin-sha256', required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--ffmpeg-sha256', required=True)
    parser.add_argument('--loader-sha256', required=True)
    parser.add_argument('--mode', choices=('effect', 'dry'), required=True)
    parser.add_argument('--inner', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--guard-port', type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument('--parent-net', type=int, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.run_synthetic_obs:
        parser.error('Explicit --run-synthetic-obs is required.')
    args.bundle, args.host, args.plugin, args.runtime = (path.resolve(strict=True) for path in
                                                          (args.bundle, args.host, args.plugin, args.runtime))
    binary = args.plugin / 'Contents/x86_64-linux' / (args.plugin.stem + '.so')
    ffmpeg = args.runtime / 'bin/ffmpeg'
    lib = args.runtime / 'lib/x86_64-linux-gnu'
    loader = lib / 'ld-linux-x86-64.so.2'
    for path, expected in ((args.bundle,args.bundle_sha256),(args.host,args.host_sha256),
                           (binary,args.plugin_sha256),(ffmpeg,args.ffmpeg_sha256),(loader,args.loader_sha256)):
        if not re.fullmatch('[0-9a-f]{64}', expected) or not path.is_file() or digest(path) != expected:
            parser.error('A required test file does not match its SHA-256.')
    if not args.inner:
        with socket.socket() as guard:
            guard.bind(('127.0.0.1', 0)); guard.listen(1)
            command = ['unshare', '--user', '--map-root-user', '--net', sys.executable, str(Path(__file__).resolve()),
                       '--run-synthetic-obs', '--inner', '--guard-port', str(guard.getsockname()[1]),
                       '--parent-net', str(os.stat('/proc/self/ns/net').st_ino), '--mode', args.mode,
                       '--bundle', str(args.bundle), '--bundle-sha256', args.bundle_sha256,
                       '--host', str(args.host), '--host-sha256', args.host_sha256,
                       '--plugin', str(args.plugin), '--plugin-sha256', args.plugin_sha256,
                       '--runtime', str(args.runtime), '--ffmpeg-sha256', args.ffmpeg_sha256,
                       '--loader-sha256', args.loader_sha256]
            return subprocess.run(command, stdin=subprocess.DEVNULL, timeout=180).returncode
    if os.getuid() != 0:
        raise RuntimeError('Private user namespace missing.')
    box = {}
    original_summary = smoke.ts_timing_observer.summarize_packets
    def create(port, capture):
        relay = EffectRelay(port, capture, host=args.host, plugin=args.plugin,
                            ffmpeg_prefix=[str(loader), '--library-path', str(lib), str(ffmpeg)],
                            enabled=args.mode == 'effect')
        box['relay'] = relay
        return relay
    def summarize(packets, chunks, timestamp):
        result = original_summary(packets, chunks, timestamp)
        stats = dict(box['relay'].stats)
        if stats['frames'] < 48000 or not stats['input_energy'] or not stats['output_energy']:
            raise RuntimeError('Synthetic VST3 relay did not process enough audio.')
        if stats.get('decoder_exited') is not True or stats.get('encoder_exited') is not True:
            raise RuntimeError('Synthetic relay processes did not stop.')
        if stats['enabled'] and stats.get('snapshot_removed') is not True:
            raise RuntimeError('Synthetic VST3 snapshot was not removed.')
        if not stats['enabled'] and stats['input_energy'] != stats['output_energy']:
            raise RuntimeError('Dry relay changed PCM data.')
        if stats['enabled'] and stats['output_energy'] >= stats['input_energy'] * .8:
            raise RuntimeError('Expected synthetic VST3 gain change was not observed.')
        stats['longest_chunk_ms'] = round(stats['longest_chunk_ms'], 3)
        result['vst3_test_relay'] = stats
        return result
    smoke.ts_timing_observer.LoopbackRelay = create
    smoke.ts_timing_observer.summarize_packets = summarize
    sys.argv = ['flatpak_obs_hls_smoke.py', '--inner', '--guard-port', str(args.guard_port),
                '--parent-net', str(args.parent_net), '--bundle', str(args.bundle),
                '--expected-sha256', args.bundle_sha256, '--run-synthetic-recording', '--live-audio',
                '--repeat', '--vst2-product', '--vst2-control', '--observe-transport']
    try:
        return smoke.inner(smoke.arguments())
    except Exception:
        relay = box.get('relay')
        if relay is not None:
            print('Synthetic relay state: ' + repr({'error': relay.error, 'child_error': relay.child_error,
                  'stats': relay.stats, 'sent_bytes': relay.sent_bytes}), file=sys.stderr)
        raise


if __name__ == '__main__':
    raise SystemExit(main())
