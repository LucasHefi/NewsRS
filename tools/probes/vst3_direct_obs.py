#!/usr/bin/env python3
"""Record a packaged live bridge with or without its own VST3 effect in isolated OBS.

Only hash-pinned local test files, synthetic audio, a disposable Flatpak and a
private loopback-only network are used. There is no external streaming.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile

import flatpak_obs_hls_smoke as smoke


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
    parser.add_argument('--mode', choices=('dry', 'effect'), required=True)
    parser.add_argument('--inner', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--guard-port', type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument('--parent-net', type=int, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.run_synthetic_obs:
        parser.error('Explicit --run-synthetic-obs is required.')
    args.bundle, args.host, args.plugin = (path.resolve(strict=True) for path in (args.bundle, args.host, args.plugin))
    if args.plugin.name != 'lsp-plugins.vst3':
        parser.error('This test expects the known LSP bundle.')
    binary = args.plugin / 'Contents/x86_64-linux/lsp-plugins.so'
    for path, expected in ((args.bundle, args.bundle_sha256), (args.host, args.host_sha256), (binary, args.plugin_sha256)):
        if not re.fullmatch('[0-9a-f]{64}', expected) or not path.is_file() or digest(path) != expected:
            parser.error('A test file does not match its SHA-256.')
    if not args.inner:
        with socket.socket() as guard:
            guard.bind(('127.0.0.1', 0)); guard.listen(1)
            command = ['unshare', '--user', '--map-root-user', '--net', sys.executable, str(Path(__file__).resolve()),
                       '--run-synthetic-obs', '--inner', '--guard-port', str(guard.getsockname()[1]),
                       '--parent-net', str(os.stat('/proc/self/ns/net').st_ino), '--mode', args.mode,
                       '--bundle', str(args.bundle), '--bundle-sha256', args.bundle_sha256,
                       '--host', str(args.host), '--host-sha256', args.host_sha256,
                       '--plugin', str(args.plugin), '--plugin-sha256', args.plugin_sha256]
            return subprocess.run(command, stdin=subprocess.DEVNULL, timeout=180).returncode
    if os.getuid() != 0:
        raise RuntimeError('Private user namespace missing.')
    with tempfile.TemporaryDirectory(prefix='newsrs-live-vst3-obs-input-') as directory:
        source = Path(directory)
        shutil.copyfile(args.host, source / 'vst3-host'); (source / 'vst3-host').chmod(0o500)
        shutil.copytree(args.plugin, source / args.plugin.name, symlinks=False)
        runner = smoke.hls.RUNNER
        temp = "tempfile.TemporaryDirectory(prefix='newsrs-flatpak-hls-data-')"
        if runner.count(temp) != 1:
            raise RuntimeError('Unexpected data-directory fixture.')
        runner = runner.replace(temp, "tempfile.TemporaryDirectory(prefix='newsrs-flatpak-hls-data-',dir=os.environ['XDG_DATA_HOME'])", 1)
        if args.mode == 'effect':
            anchor = "   started=check(client.post('/api/v1/obs/hls-bridge/start',json={'allow_local_clients':True,'ffmpeg_source':selected_source}))"
            if runner.count(anchor) != 1:
                raise RuntimeError('Unexpected bridge fixture.')
            setup = f"""   inputs=root/'vst3-inputs';inputs.mkdir(mode=0o700)
   host=inputs/'vst3-host';shutil.copyfile({str(source / 'vst3-host')!r},host);host.chmod(0o500)
   plugin=inputs/'lsp-plugins.vst3';shutil.copytree({str(source / args.plugin.name)!r},plugin)
   scanned=check(client.post('/api/v1/vst3/scan',json={{'host_path':str(host),'plugin_path':str(plugin),'confirmed':True}}))
   config={{'host_path':str(host),'plugin_path':str(plugin),'class_id':'647370206B31732020202020756E7363','snapshot_signature':scanned['snapshot_signature'],'parameters':[{{'id':536350147,'value':.5}}],'confirmed':True}}
   started=check(client.post('/api/v1/obs/hls-bridge/start',json={{'allow_local_clients':True,'ffmpeg_source':selected_source,'live_vst3':config}}))"""
            runner = runner.replace(anchor, setup, 1)
            revoke = "    if sys.stdin.readline().strip()!='revoke':raise RuntimeError('Invalid test control')"
            if runner.count(revoke) != 1:
                raise RuntimeError('Unexpected test control fixture.')
            runner = runner.replace(revoke, revoke + "\n    if check(client.get('/api/v1/obs/hls-bridge/live-effect-status'))['state'] not in ('active','ready'):raise RuntimeError('Live effect failed')", 1)
        smoke.hls.RUNNER = runner
        original_popen = subprocess.Popen
        def popen(command, *pos, **kwargs):
            if (isinstance(command, list) and command[:3] == ['flatpak', 'run', '--user']
                    and smoke.hls.APP in command and '--command=python3' in command and '-c' in command):
                command = list(command)
                command[command.index('--no-session-bus')] = '--session-bus'
                command.insert(command.index('--share=network'), '--filesystem=' + str(source) + ':ro')
                command.insert(command.index('--share=network'), '--filesystem=' + kwargs['env']['XDG_DATA_HOME'] + ':rw')
                command = ['dbus-run-session', '--'] + command
            return original_popen(command, *pos, **kwargs)
        subprocess.Popen = popen
        sys.argv = ['flatpak_obs_hls_smoke.py', '--inner', '--guard-port', str(args.guard_port),
                    '--parent-net', str(args.parent_net), '--bundle', str(args.bundle),
                    '--expected-sha256', args.bundle_sha256, '--run-synthetic-recording', '--live-audio', '--repeat']
        return smoke.inner(smoke.arguments())


if __name__ == '__main__':
    raise SystemExit(main())
