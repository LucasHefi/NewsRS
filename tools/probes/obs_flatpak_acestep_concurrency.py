#!/usr/bin/env python3
"""Synthetic Flatpak ACE-Step and isolated OBS/NVENC concurrency measurement.

Only this probe's own descendants are observed. OBS's mandatory isolation
negative control runs before it launches; no real profile or stream is used.
"""
import argparse
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time

from obs_deb_yue_concurrency import is_descendant, processes, stop

ROOT=Path(__file__).resolve().parents[2]
OBS=ROOT/'tools/probes/obs_nvenc_isolation.py'
MUSIC=ROOT/'tools/probes/flatpak_acestep_browser.py'


def own_ace_pid(parent):
    table=processes()
    for pid,(_ppid,name) in table.items():
        if not name.startswith('python') or not is_descendant(pid,parent,table):continue
        try:args=(Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')
        except OSError:continue
        if b'/newsrs-driver.py' in args:return pid
    return None


def own_gpu_memory(nvml,gpu,parent):
    pid=own_ace_pid(parent)
    if pid is None:return None
    try:fd=os.pidfd_open(pid)
    except ProcessLookupError:return None
    try:
        if select.select([fd],[],[],0)[0] or own_ace_pid(parent)!=pid:return None
        running=(list(nvml.nvmlDeviceGetComputeRunningProcesses(gpu))+
                 list(nvml.nvmlDeviceGetGraphicsRunningProcesses(gpu)))
        values=[int(p.usedGpuMemory) for p in running if p.pid==pid and isinstance(p.usedGpuMemory,int)
                and 0<p.usedGpuMemory<2**63]
        return max(values) if values and not select.select([fd],[],[],0)[0] else None
    finally:os.close(fd)


def stop_music(process):
    if process and process.poll() is None:
        process.terminate()
        try:process.wait(timeout=65)
        except subprocess.TimeoutExpired:
            process.kill();process.wait(timeout=10)


def main():
    signal.signal(signal.SIGTERM,lambda signum,_frame:sys.exit(128+signum))
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-concurrency',action='store_true')
    parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--bundle-sha256',required=True)
    parser.add_argument('--deb',type=Path,required=True);parser.add_argument('--deb-sha256',required=True)
    parser.add_argument('--upstream',type=Path,required=True);parser.add_argument('--chromium',type=Path,required=True)
    parser.add_argument('--profile', choices=('360p30', '1080p30'), default='360p30')
    parser.add_argument('--observe-seconds', type=int, choices=range(4,121),
                        help='Duration of the OBS observation; defaults to 4 or 15 seconds by profile.')
    parser.add_argument('--music-steps', type=int, choices=range(1,65), default=32,
                        help='Inference steps for the 45-second synthetic music task.')
    parser.add_argument('--start-after-obs-ready',action='store_true',
                        help='Begin the music probe only after isolated OBS confirms active recording.')
    args=parser.parse_args()
    if not args.run_synthetic_concurrency or not args.upstream.is_absolute() or not args.chromium.is_absolute():
        parser.error('Use --run-synthetic-concurrency and absolute upstream and Chromium paths.')
    try:import pynvml
    except ImportError:parser.error('The optional pynvml test dependency is required.')
    pynvml.nvmlInit();music=obs=None
    try:
        gpu=pynvml.nvmlDeviceGetHandleByIndex(0)
        if pynvml.nvmlDeviceGetMemoryInfo(gpu).free<6500*1024*1024:
            raise RuntimeError('Not enough free GPU memory for this synthetic concurrency test.')
        control=subprocess.run([sys.executable,str(OBS),'--negative-control'],stdin=subprocess.DEVNULL,
                               capture_output=True,text=True,timeout=30,check=True)
        if json.loads(control.stdout).get('negative_control_pass') is not True:
            raise RuntimeError('OBS isolation negative control failed.')
        music_env=os.environ.copy()
        music_env['PYTHONPATH']=str(ROOT/'backend')+os.pathsep+music_env.get('PYTHONPATH','')
        with tempfile.TemporaryDirectory(prefix='newsrs-obs-sync-') as sync_path, tempfile.TemporaryFile(mode='w+t') as music_out,tempfile.TemporaryFile(mode='w+t') as obs_out:
            try:
                width,height = (1920,1080) if args.profile == '1080p30' else (640,360)
                obs_args=[sys.executable,str(OBS),'--run-synthetic-nvenc','--profile',args.profile]
                duration=args.observe_seconds or (15 if args.profile == '1080p30' else 4)
                obs_args += ['--observe-seconds',str(duration)]
                if args.profile == '1080p30': obs_args += ['--scene','motion']
                if args.start_after_obs_ready:
                    obs_args += ['--ready-directory',sync_path]
                    obs=subprocess.Popen(obs_args,stdin=subprocess.DEVNULL,stdout=obs_out,close_fds=True)
                    deadline=time.monotonic()+90
                    while time.monotonic()<deadline and obs.poll() is None:
                        marker=Path(sync_path)/'ready'
                        if marker.is_file() and not marker.is_symlink():break
                        time.sleep(.1)
                    else:raise RuntimeError('Isolated OBS did not confirm active recording.')
                music=subprocess.Popen([sys.executable,str(MUSIC),'--run-synthetic-gpu','--long-run','--long-steps',str(args.music_steps),
                    '--bundle',str(args.bundle),'--bundle-sha256',args.bundle_sha256,'--deb',str(args.deb),
                    '--deb-sha256',args.deb_sha256,'--upstream',str(args.upstream),'--chromium',str(args.chromium)],
                    stdin=subprocess.DEVNULL,stdout=music_out,env=music_env,close_fds=True)
                if not args.start_after_obs_ready:
                    deadline=time.monotonic()+180
                    while time.monotonic()<deadline and music.poll() is None:
                        memory=own_gpu_memory(pynvml,gpu,music.pid)
                        if memory is not None and memory>2*1024**3:break
                        time.sleep(.2)
                    else:raise RuntimeError('Own ACE-Step GPU allocation was not observed.')
                    obs=subprocess.Popen(obs_args,stdin=subprocess.DEVNULL,stdout=obs_out,close_fds=True)
                samples=[];deadline=time.monotonic()+max(240,duration+90)
                while time.monotonic()<deadline and (obs.poll() is None or music.poll() is None):
                    now=time.monotonic()
                    memory=own_gpu_memory(pynvml,gpu,music.pid) if music.poll() is None else None
                    owned=set()
                    if obs.poll() is None:
                        table=processes()
                        owned={pid for pid,(_parent,name) in table.items() if name=='obs' and is_descendant(pid,obs.pid,table)}
                    matching=[session for session in pynvml.nvmlDeviceGetEncoderSessions(gpu)
                              if session.pid in owned and session.hResolution==width and session.vResolution==height]
                    if memory and matching:samples.append({'time':now,'bytes':memory,'sessions':len(matching)})
                    time.sleep(.2)
                if music.poll() is None or obs.poll() is None:raise RuntimeError('Concurrent probe timed out.')
                if music.returncode or obs.returncode:raise RuntimeError('Music or isolated OBS probe failed.')
                music_out.seek(0);music_result=json.load(music_out)
                obs_out.seek(0);obs_result=json.load(obs_out)
                record=obs_result.get('test',{}).get('recording',{})
                start,end=record.get('active_initial_monotonic',0),record.get('active_later_monotonic',0)
                overlap=[sample for sample in samples if start<=sample['time']<=end]
                if (not music_result.get('ok') or not music_result.get('cuda_diffusion_marker_observed')
                        or not obs_result.get('negative_control_pass') or not obs_result.get('isolation_pass')
                        or not obs_result.get('test',{}).get('ok') or not record.get('recording_active')
                        or not record.get('recording_stopped') or record.get('stream_active') is not False
                        or record.get('audio',{}).get('tone_to_control_ratio',0)<10 or not overlap
                        or (args.profile == '1080p30' and record.get('motion_frame_changes',0)<3)):
                    raise RuntimeError('Synthetic recording, audio or simultaneous owned GPU samples were not confirmed.')
                print(json.dumps({'ok':True,'profile':args.profile,'simultaneous_owned_nvenc_and_ace_gpu_memory_samples':len(overlap),
                    'music_started_after_obs_recording_ready':args.start_after_obs_ready,
                    'sample_interval_seconds':.2,'observed_recording_window_seconds':round(end-start,3),
                    'first_observed_offset_seconds':round(overlap[0]['time']-start,3),
                    'last_observed_offset_seconds':round(overlap[-1]['time']-start,3),
                    'max_own_model_gpu_bytes_sampled':max(item['bytes'] for item in overlap),
                    'other_session_information_retained':False,'gpu_activity_inferred_from_allocation':False,
                    'music':music_result,'obs':obs_result},indent=2))
            finally:
                stop(obs);stop_music(music)
    finally:pynvml.nvmlShutdown()


if __name__=='__main__':main()
