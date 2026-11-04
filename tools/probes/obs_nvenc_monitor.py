#!/usr/bin/env python3
"""Observe only our isolated OBS NVENC sessions, optionally beside the GPU worker.

The probe requires optional pynvml, does not change GPU settings and discards
information about all other encoder sessions. Model and OBS use disposable data.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from obs_deb_yue_concurrency import gpu_child, is_descendant, processes, stop

ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / 'tools/probes/obs_nvenc_isolation.py'
MUSIC = ROOT / 'tools/probes/flatpak_bundle_gpu.py'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--run-synthetic-nvenc', action='store_true')
    group.add_argument('--run-synthetic-concurrency', action='store_true')
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--bundle-sha256')
    parser.add_argument('--deb', type=Path)
    parser.add_argument('--deb-sha256')
    parser.add_argument('--profile', choices=('360p30','1080p30'), default='360p30')
    parser.add_argument('--scene', choices=('static','motion'), default='static')
    parser.add_argument('--observe-seconds', type=int, choices=range(4,31), default=4)
    parser.add_argument('--prevent-early-end', action='store_true',
                        help='Exercise the explicit experimental YuE2 duration option.')
    args = parser.parse_args()
    width,height = (640,360) if args.profile == '360p30' else (1920,1080)
    if args.run_synthetic_concurrency and not all((args.bundle, args.bundle_sha256, args.deb, args.deb_sha256)):
        parser.error('Concurrency requires explicit bundle, DEB, and their SHA-256 digests.')
    if args.prevent_early_end and not args.run_synthetic_concurrency:
        parser.error('The duration option requires the concurrent music probe.')
    try:import pynvml
    except ImportError:parser.error('Optional pynvml test dependency is missing.')
    pynvml.nvmlInit()
    obs = music = None
    samples = []
    music_samples = []
    music_memory_samples = []
    with tempfile.TemporaryFile(mode='w+t') as obs_output, tempfile.TemporaryFile(mode='w+t') as music_output:
        try:
            gpu = pynvml.nvmlDeviceGetHandleByIndex(0)
            free = pynvml.nvmlDeviceGetMemoryInfo(gpu).free
            if args.run_synthetic_concurrency and free < 6_500 * 1024 * 1024:
                raise RuntimeError('Not enough free GPU memory for the synthetic concurrency probe.')
            if args.run_synthetic_concurrency:
                music_command = [str(ROOT/'.venv/bin/python'),str(MUSIC),'--run-synthetic-gpu','--long-run',
                    '--bundle',str(args.bundle),'--bundle-sha256',args.bundle_sha256,
                    '--deb',str(args.deb),'--deb-sha256',args.deb_sha256]
                if args.prevent_early_end:music_command.append('--prevent-early-end')
                music = subprocess.Popen(music_command,
                    stdin=subprocess.DEVNULL,stdout=music_output,close_fds=True,
                    env={**os.environ,'PYTHONPATH':str(ROOT/'backend')})
                deadline=time.monotonic()+150
                while time.monotonic()<deadline and music.poll() is None:
                    if gpu_child(music.pid) is not None:break
                    time.sleep(.1)
                else:raise RuntimeError('Own GPU worker did not start.')
            obs=subprocess.Popen([sys.executable,str(OBS),'--run-synthetic-nvenc','--profile',args.profile,
                                  '--scene',args.scene,'--observe-seconds',str(args.observe_seconds)],
                                 stdin=subprocess.DEVNULL,stdout=obs_output,close_fds=True)
            deadline=time.monotonic()+180
            while time.monotonic()<deadline and (obs.poll() is None or (music and music.poll() is None)):
                now=time.monotonic()
                engine_pid=gpu_child(music.pid) if music and music.poll() is None else None
                if engine_pid is not None:
                    music_samples.append(now)
                    gpu_processes=(list(pynvml.nvmlDeviceGetComputeRunningProcesses(gpu))
                                   +list(pynvml.nvmlDeviceGetGraphicsRunningProcesses(gpu)))
                    sizes=[int(process.usedGpuMemory) for process in gpu_processes
                           if process.pid==engine_pid and isinstance(process.usedGpuMemory,int)
                           and 0<process.usedGpuMemory<2**63]
                    if sizes:music_memory_samples.append({'time':now,'bytes':max(sizes)})
                if obs.poll() is None:
                    table=processes()
                    owned={pid for pid,(_,name) in table.items() if name=='obs' and is_descendant(pid,obs.pid,table)}
                    for session in pynvml.nvmlDeviceGetEncoderSessions(gpu):
                        if session.pid in owned and session.hResolution==width and session.vResolution==height:
                            samples.append({'time':now,'codec_type':int(session.codecType),
                                            'width':int(session.hResolution),'height':int(session.vResolution)})
                time.sleep(.2)
            if obs.poll() is None or (music and music.poll() is None):raise RuntimeError('Probe timed out.')
            obs_output.seek(0);obs_result=json.load(obs_output)
            music_result=None
            if music:
                music_output.seek(0);music_result=json.load(music_output)
            record=obs_result.get('test',{}).get('recording',{})
            start,end=record.get('active_initial_monotonic',0),record.get('active_later_monotonic',0)
            overlapping=[t for t in music_samples if start<=t<=end]
            matching=[s for s in samples if start<=s['time']<=end]
            memory=[s for s in music_memory_samples if start<=s['time']<=end]
            shared_times={s['time'] for s in matching}&{s['time'] for s in memory}
            result={'ok':bool(obs.returncode==0 and matching
                              and (not music or (music.returncode==0 and shared_times))),
                'isolation':obs_result,'owned_nvenc_session_samples_during_recording':len(matching),
                'owned_nvenc_codecs':sorted({s['codec_type'] for s in matching}),
                'owned_music_process_samples_during_recording':len(overlapping),
                'owned_music_gpu_memory_samples_during_recording':len(memory),
                'owned_music_gpu_bytes_sampled_max':max((s['bytes'] for s in memory),default=None),
                'simultaneous_nvenc_and_music_gpu_memory_samples':len(shared_times),
                'sample_interval_seconds':.2,'requested_profile':args.profile,'requested_scene':args.scene,
                'requested_observation_seconds':args.observe_seconds,
                'requested_prevent_early_end':args.prevent_early_end,'music':music_result,
                'gpu_activity_inferred_from_process_existence':False,
                'other_session_information_retained':False,'system_configuration_changed':False}
            print(json.dumps(result,indent=2))
            return 0 if result['ok'] else 1
        finally:
            stop(obs);stop(music)
            pynvml.nvmlShutdown()


if __name__ == '__main__':
    sys.exit(main())
