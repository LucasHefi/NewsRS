#!/usr/bin/env python3
"""Record a packaged live bridge with or without its own VST3 effect in isolated OBS.

Only hash-pinned local test files, test audio, a disposable Flatpak and a
private loopback-only network are used. There is no external streaming.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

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
    parser.add_argument('--mode', choices=('dry', 'effect', 'bypass', 'skip-reset', 'skip-reset-delay', 'failure-fallback', 'failure-stop'), required=True)
    parser.add_argument('--known-effect', choices=('compressor', 'graphic-eq'), default='compressor')
    parser.add_argument('--observe-continuity', action='store_true', help='Measure synthetic stereo tone in 50 ms windows with a continuously enabled effect.')
    parser.add_argument('--generated-audio', type=Path, help='Pinned generated test WAV under data/spikes.')
    parser.add_argument('--audio-sha256', help='Expected SHA-256 of the generated test WAV.')
    parser.add_argument('--inner', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--guard-port', type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument('--parent-net', type=int, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.run_synthetic_obs:
        parser.error('Explicit --run-synthetic-obs is required.')
    if args.known_effect != 'compressor' and args.mode not in ('effect', 'bypass'):
        parser.error('The graphic EQ is only supported by effect and bypass probes.')
    if args.observe_continuity and args.mode != 'effect':
        parser.error('Continuity observation requires a continuously enabled effect.')
    if bool(args.generated_audio) != bool(args.audio_sha256):
        parser.error('Generated audio requires its SHA-256.')
    if args.generated_audio:
        if args.mode != 'effect' or args.observe_continuity or args.known_effect != 'compressor':
            parser.error('Generated audio requires the standalone compressor effect test.')
        source=args.generated_audio
        if source.is_symlink(): parser.error('Generated reference must not be a symbolic link.')
        source=source.resolve(strict=True)
        if (not source.is_relative_to((smoke.ROOT/'data/spikes').resolve()) or not source.is_file()
                or not re.fullmatch('[0-9a-f]{64}',args.audio_sha256) or digest(source)!=args.audio_sha256):
            parser.error('Generated reference does not match its expected hash.')
        args.generated_audio=source
    args.bundle, args.host, args.plugin = (path.resolve(strict=True) for path in (args.bundle, args.host, args.plugin))
    expected_name = 'LongDelay.vst3' if args.mode == 'skip-reset-delay' else 'Failure.vst3' if args.mode in ('failure-fallback', 'failure-stop') else 'lsp-plugins.vst3'
    if args.plugin.name != expected_name:
        parser.error('Unexpected test VST3 bundle.')
    binary = args.plugin / 'Contents/x86_64-linux' / (args.plugin.stem + '.so')
    for path, expected in ((args.bundle, args.bundle_sha256), (args.host, args.host_sha256), (binary, args.plugin_sha256)):
        if not re.fullmatch('[0-9a-f]{64}', expected) or not path.is_file() or digest(path) != expected:
            parser.error('A test file does not match its SHA-256.')
    if not args.inner:
        with socket.socket() as guard:
            guard.bind(('127.0.0.1', 0)); guard.listen(1)
            command = ['unshare', '--user', '--map-root-user', '--net', sys.executable, str(Path(__file__).resolve()),
                       '--run-synthetic-obs', '--inner', '--guard-port', str(guard.getsockname()[1]),
                       '--parent-net', str(os.stat('/proc/self/ns/net').st_ino), '--mode', args.mode,
                       '--known-effect', args.known_effect,
                       '--bundle', str(args.bundle), '--bundle-sha256', args.bundle_sha256,
                       '--host', str(args.host), '--host-sha256', args.host_sha256,
                       '--plugin', str(args.plugin), '--plugin-sha256', args.plugin_sha256]
            if args.observe_continuity:
                command.append('--observe-continuity')
            if args.generated_audio:
                command.extend(['--generated-audio',str(args.generated_audio),'--audio-sha256',args.audio_sha256])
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
        if args.mode in ('effect', 'bypass', 'skip-reset', 'skip-reset-delay', 'failure-fallback', 'failure-stop'):
            anchor = "   started=check(client.post('/api/v1/obs/hls-bridge/start',json={'allow_local_clients':True,'ffmpeg_source':selected_source}))"
            if runner.count(anchor) != 1:
                raise RuntimeError('Unexpected bridge fixture.')
            synthetic = args.mode in ('skip-reset-delay', 'failure-fallback', 'failure-stop')
            class_id = ('4E5253544553544C4154454E43593031' if synthetic else
                        '6473702067653136732020206172676C' if args.known_effect == 'graphic-eq' else
                        '647370206B31732020202020756E7363')
            parameters = [] if synthetic else [{'id':536350147,'value':.7 if args.known_effect == 'graphic-eq' else .5}]
            setup = f"""   inputs=root/'vst3-inputs';inputs.mkdir(mode=0o700)
   host=inputs/'vst3-host';shutil.copyfile({str(source / 'vst3-host')!r},host);host.chmod(0o500)
   plugin=inputs/{args.plugin.name!r};shutil.copytree({str(source / args.plugin.name)!r},plugin)
   scanned=check(client.post('/api/v1/vst3/scan',json={{'host_path':str(host),'plugin_path':str(plugin),'confirmed':True}}))
   config={{'host_path':str(host),'plugin_path':str(plugin),'class_id':{class_id!r},'snapshot_signature':scanned['snapshot_signature'],'parameters':{parameters!r},'confirmed':True}}
   config['on_failure']={'dry' if args.mode == 'failure-fallback' else 'stop'!r}
   started=check(client.post('/api/v1/obs/hls-bridge/start',json={{'allow_local_clients':True,'ffmpeg_source':selected_source,'live_vst3':config}}))"""
            runner = runner.replace(anchor, setup, 1)
            revoke = "    if sys.stdin.readline().strip()!='revoke':raise RuntimeError('Invalid test control')"
            if runner.count(revoke) != 1:
                raise RuntimeError('Unexpected test control fixture.')
            if args.mode == 'bypass':
                toggles = """    import time
    if sys.stdin.readline().strip()!='prepare-effect-control':raise RuntimeError('Invalid effect control setup')
    deadline=time.monotonic()+25
    while time.monotonic()<deadline:
     control=check(client.get('/api/v1/obs/hls-bridge/live-effect-control'))
     if control.get('state')=='active':break
     time.sleep(.05)
    else:raise RuntimeError('VST3 control did not become active: '+repr(control)+'; status='+repr(check(client.get('/api/v1/obs/hls-bridge/live-effect-status')))+'; live='+repr(check(client.get('/api/v1/obs/hls-bridge/live-status'))))
    effect_session=control['session_id']
    print(json.dumps({'phase':'vst3-ready'}),flush=True)
    for bypassed in (True,False):
     command=json.loads(sys.stdin.readline())
     if command!={'bypassed':bypassed}:raise RuntimeError('Invalid effect toggle command')
     result=check(client.post('/api/v1/obs/hls-bridge/live-effect-bypass',json={'session_id':effect_session,'bypassed':bypassed}))
     if result!={'state':'accepted'}:raise RuntimeError('Effect toggle was not accepted')
     deadline=time.monotonic()+8
     while time.monotonic()<deadline:
      control=check(client.get('/api/v1/obs/hls-bridge/live-effect-control'))
      if control.get('state')=='active' and control.get('session_id')==effect_session and control.get('bypassed') is bypassed and not control.get('pending'):break
      time.sleep(.05)
     else:raise RuntimeError('Effect toggle did not complete')
     print(json.dumps({'phase':'vst3-bypass','bypassed':bypassed}),flush=True)
"""
                runner = runner.replace(revoke, toggles + revoke, 1)
            if args.mode in ('failure-fallback', 'failure-stop'):
                wait_failure = """    import time
    if sys.stdin.readline().strip()!='await-effect-failure':raise RuntimeError('Invalid effect control setup')
    deadline=time.monotonic()+25;observed_active=False
    while time.monotonic()<deadline:
     status=check(client.get('/api/v1/obs/hls-bridge/live-effect-status'))
     observed_active=observed_active or status.get('state')=='active'
     if status.get('state')=='fallback' and observed_active:break
     time.sleep(.05)
    else:raise RuntimeError('Active effect did not transition to fallback')
    if check(client.get('/api/v1/obs/hls-bridge/live-effect-control'))!={'state':'inactive'}:raise RuntimeError('Failed effect remains controllable')
    if check(client.get('/api/v1/obs/hls-bridge/live-status')).get('phase')!='sending':raise RuntimeError('Live audio stopped after effect failure')
    print(json.dumps({'phase':'vst3-fallback'}),flush=True)
"""
                if args.mode == 'failure-stop':
                    wait_failure = (wait_failure.replace("status.get('state')=='fallback'", "status.get('state')=='failed'")
                        .replace("get('phase')!='sending'", "get('phase')!='failed'")
                        .replace("Live audio stopped after effect failure", "Live audio did not stop after effect failure")
                        .replace("'phase':'vst3-fallback'", "'phase':'vst3-failed'"))
                runner = runner.replace(revoke, wait_failure + revoke, 1)
            allowed = "('fallback',)" if args.mode == 'failure-fallback' else "('failed',)" if args.mode == 'failure-stop' else "('active','ready')"
            runner = runner.replace(revoke, revoke + f"\n    if check(client.get('/api/v1/obs/hls-bridge/live-effect-status'))['state'] not in {allowed}:raise RuntimeError('Unexpected live effect state')", 1)
        smoke.hls.RUNNER = runner
        if args.generated_audio:
            original_generated = smoke.generated_audio_experiment
            def measured(experiment, reference_pcm, full_track=False):
                program = original_generated(experiment, reference_pcm, full_track)
                anchor = "  unrelated=similarity([rng.uniform(200,10000) for _ in reference_envelope],captured)"
                if anchor not in program: raise RuntimeError('Unexpected generated-audio comparison fixture.')
                gain = '''  offset=round(comparison['capture_offset_seconds']/.05)
  start_reference=max(0,-offset);start_capture=max(0,offset);count=round(comparison['overlap_seconds']/.05)
  captured_envelope=_envelope(captured)
  original=reference_envelope[start_reference:start_reference+count];processed=captured_envelope[start_capture:start_capture+count]
  if len(original)!=count or len(processed)!=count or sum(original)<=0:raise RuntimeError('Invalid gain comparison')
  gain_ratio=sum(processed)/sum(original)
  if not .02<gain_ratio<.85:raise RuntimeError('Expected compressor attenuation not observed: '+str(gain_ratio))
'''
                return program.replace(anchor,gain+anchor,1).replace("'generated_audio_similarity':comparison", "'gain_ratio':round(gain_ratio,4),'generated_audio_similarity':comparison",1)
            smoke.generated_audio_experiment=measured
        if args.observe_continuity:
            smoke.OBS_EXPERIMENT = 'NEWSRS_FULL_TRACK_MARKER=True\n' + smoke.add_transport_diagnostic(smoke.OBS_EXPERIMENT).replace('run(),timeout=35', 'run(),timeout=55', 1)
        original_popen = subprocess.Popen
        original_run = subprocess.run
        processes = {}
        def popen(command, *pos, **kwargs):
            if (isinstance(command, list) and command[:3] == ['flatpak', 'run', '--user']
                    and smoke.hls.APP in command and '--command=python3' in command and '-c' in command):
                command = list(command)
                if args.mode in ('skip-reset', 'skip-reset-delay'):
                    index = command.index('-c') + 1
                    program = command[index]
                    before = "    result=check(client.post('/api/v1/obs/hls-bridge/live-skip',json={'playback_id':current['playback_id']}))"
                    after = "    print(json.dumps({'phase':'manual_skipped','accepted':True,'playlist_unchanged':True}),flush=True)"
                    if program.count(before) != 1 or program.count(after) != 1:
                        raise RuntimeError('Unexpected manual skip fixture.')
                    program = program.replace(before, "    prior_effect=check(client.get('/api/v1/obs/hls-bridge/live-effect-control'))\n    if prior_effect.get('state')!='active':raise RuntimeError('No active VST3 session')\n" + before, 1)
                    wait = """    import time
    deadline=time.monotonic()+12
    while time.monotonic()<deadline:
     refreshed=check(client.get('/api/v1/obs/hls-bridge/live-effect-control'))
     if refreshed.get('state')=='active' and refreshed.get('session_id')!=prior_effect['session_id']:break
     time.sleep(.05)
    else:raise RuntimeError('VST3 session did not reset after skip')
"""
                    command[index] = program.replace(after, wait + after, 1)
                command[command.index('--no-session-bus')] = '--session-bus'
                command.insert(command.index('--share=network'), '--filesystem=' + str(source) + ':ro')
                command.insert(command.index('--share=network'), '--filesystem=' + kwargs['env']['XDG_DATA_HOME'] + ':rw')
                command = ['dbus-run-session', '--'] + command
                process = original_popen(command, *pos, **kwargs)
                processes['flatpak'] = process
                return process
            return original_popen(command, *pos, **kwargs)
        subprocess.Popen = popen
        if args.mode in ('bypass', 'failure-fallback', 'failure-stop') or args.observe_continuity:
            def run(command, *pos, **kwargs):
                if not (isinstance(command, list) and len(command) >= 3 and command[1:3] == ['-c', smoke.OBS_CHILD]):
                    return original_run(command, *pos, **kwargs)
                command = list(command)
                if command[-1].count('   await asyncio.sleep(12)') != 1:
                    raise RuntimeError('Unexpected OBS recording interval.')
                command[-1] = command[-1].replace('   await asyncio.sleep(12)', '   await asyncio.sleep(24)', 1).replace('run(),timeout=35', 'run(),timeout=55', 1)
                if args.observe_continuity:
                    return original_run(command, *pos, **kwargs)
                if args.mode == 'failure-stop':
                    before="if not good or not any(i>=18 for i in good):raise RuntimeError('repeat stereo tones missing from recording')"
                    after="if len(good)<3 or any(max(row)>=300 for row in windows[20:]):raise RuntimeError('Expected tone followed by silence was not recorded')"
                    if command[-1].count(before)!=1:raise RuntimeError('Unexpected failure stop audio fixture.')
                    command[-1]=command[-1].replace(before,after,1)
                errors = []
                def toggle():
                    try:
                        process = processes['flatpak']
                        if args.mode in ('failure-fallback', 'failure-stop'):
                            process.stdin.write('await-effect-failure\n'); process.stdin.flush()
                            expected='vst3-failed' if args.mode == 'failure-stop' else 'vst3-fallback'
                            if smoke.hls.read_event(process, timeout=35) != {'phase':expected}:
                                raise RuntimeError('Effect failure did not enter the expected state.')
                            return
                        process.stdin.write('prepare-effect-control\n'); process.stdin.flush()
                        if smoke.hls.read_event(process, timeout=35) != {'phase':'vst3-ready'}:
                            raise RuntimeError('Effect control was not ready.')
                        for enabled in (True, False):
                            time.sleep(4 if enabled else 6)
                            process.stdin.write('{"bypassed":' + ('true' if enabled else 'false') + '}\n'); process.stdin.flush()
                            if smoke.hls.read_event(process, timeout=12) != {'phase':'vst3-bypass','bypassed':enabled}:
                                raise RuntimeError('Effect switch did not complete.')
                    except Exception as error:
                        errors.append(str(error))
                thread = threading.Thread(target=toggle, daemon=True); thread.start()
                result = original_run(command, *pos, **kwargs)
                thread.join(timeout=10)
                if thread.is_alive() or errors:
                    raise RuntimeError('Effect control experiment failed: ' + repr(errors))
                if result.returncode == 0:
                    observed = json.loads(result.stdout)['obs_smoke']['integration']['frequency_windows']
                    low = [i for i, row in enumerate(observed) if 800 < row[0] < 2000 and 800 < row[3] < 2000
                           and row[0] > 4 * row[1] and row[3] > 4 * row[2]]
                    high = [i for i, row in enumerate(observed) if 3000 < row[0] < 5000 and 3000 < row[3] < 5000
                            and row[0] > 4 * row[1] and row[3] > 4 * row[2]]
                    if args.mode != 'failure-stop' and (len(high) < 3 or len([i for i in low if i < min(high)]) < 3):
                        raise RuntimeError('OBS did not record the expected wet/dry stereo pattern.')
                    if args.mode == 'failure-stop' and len(low)<3:
                        raise RuntimeError('OBS did not record the expected processed stereo before failure.')
                    if args.mode == 'bypass' and len([i for i in low if i > max(high)]) < 3:
                        raise RuntimeError('OBS did not record return to wet stereo.')
                return result
            subprocess.run = run
        sys.argv = ['flatpak_obs_hls_smoke.py', '--inner', '--guard-port', str(args.guard_port),
                    '--parent-net', str(args.parent_net), '--bundle', str(args.bundle),
                    '--expected-sha256', args.bundle_sha256, '--run-synthetic-recording', '--live-audio']
        if args.generated_audio:
            sys.argv.extend(['--generated-audio',str(args.generated_audio),'--expected-audio-sha256',args.audio_sha256,'--full-track'])
        else:
            sys.argv.append('--manual-skip' if args.mode in ('skip-reset', 'skip-reset-delay') else '--repeat')
        if args.mode == 'skip-reset-delay':
            sys.argv.extend(['--manual-skip-after','4'])
        return smoke.inner(smoke.arguments())


if __name__ == '__main__':
    raise SystemExit(main())
