#!/usr/bin/env python3
"""Synthetic playlist/OBS recording and GPU job in one disposable dataset."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import wave

from obs_deb_yue_concurrency import stop
from obs_flatpak_acestep_concurrency import own_gpu_memory, stop_music

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-concurrency',action='store_true')
    parser.add_argument('--record-new-generated',action='store_true',help='Record the just-generated song after generation completes.')
    parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--bundle-sha256',required=True)
    parser.add_argument('--upstream',type=Path,required=True)
    parser.add_argument('--generated-audio',type=Path,required=True);parser.add_argument('--audio-sha256',required=True)
    args=parser.parse_args()
    if not args.run_synthetic_concurrency or not args.upstream.is_absolute():
        parser.error('The explicit synthetic flag and an absolute upstream path are required.')
    import pynvml
    pynvml.nvmlInit(); obs=watcher=None
    try:
        gpu=pynvml.nvmlDeviceGetHandleByIndex(0)
        if pynvml.nvmlDeviceGetMemoryInfo(gpu).free < 6500*1024**2:
            raise RuntimeError('Not enough free GPU memory for the synthetic job.')
        with tempfile.TemporaryDirectory(prefix='newsrs-shared-',dir='/tmp') as directory, tempfile.TemporaryFile(mode='w+t') as output:
            shared=Path(directory);data=shared/'data'
            try:
                command=[sys.executable,str(ROOT/'tools/probes/flatpak_obs_hls_smoke.py'),
                    '--run-synthetic-recording','--bundle',str(args.bundle),'--expected-sha256',args.bundle_sha256,
                    '--live-audio','--generated-audio',str(args.generated_audio),'--expected-audio-sha256',args.audio_sha256,
                    '--full-track','--shared-test-parent',str(shared),'--synthetic-acestep-root',str(args.upstream)]
                if args.record_new_generated:command.append('--record-new-generated')
                obs=subprocess.Popen(command,
                    stdin=subprocess.DEVNULL,stdout=output,close_fds=True)
                deadline=time.monotonic()+120
                while not (shared/'ready').is_file():
                    if obs.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Shared Flatpak dataset did not become ready.')
                    time.sleep(.1)
                env=os.environ.copy();env.update({'NEWSRS_DATA_DIR':str(data),'PYTHONPATH':str(ROOT/'backend')})
                watcher=subprocess.Popen([sys.executable,'-m','newsrs.music_watch','--run','--poll-seconds','1'],
                    env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True,start_new_session=True)
                deadline=time.monotonic()+30
                while not (data/'.music-watch.status').is_file() or not list(data.glob('.ace-*.sock')):
                    if watcher.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Host watcher did not become ready.')
                    time.sleep(.1)
                (shared/'start-ace').touch()
                samples=[];job_id=None;completed=False;saw_cuda=False;deadline=time.monotonic()+240
                while time.monotonic()<deadline:
                    if (shared/'ace-error.txt').exists():raise RuntimeError('Flatpak job request failed: '+(shared/'ace-error.txt').read_text()[:500])
                    if (shared/'ace-job.json').exists() and job_id is None:
                        job_id=json.loads((shared/'ace-job.json').read_text())['job_id']
                    if watcher.poll() is not None:raise RuntimeError('Host watcher exited during the job.')
                    memory=own_gpu_memory(pynvml,gpu,watcher.pid)
                    if memory:samples.append((time.monotonic(),memory))
                    for log in (data/'music-staging').glob('*/worker.log'):
                        try:
                            if b'DiT diffusion via PyTorch (cuda)' in log.read_bytes():saw_cuda=True
                        except OSError:pass
                    if job_id:
                        with sqlite3.connect(data/'newsrs.sqlite3',timeout=2) as db:
                            row=db.execute('SELECT status,result_id FROM generation_jobs WHERE id=?',(job_id,)).fetchone()
                        if row and row[0] in ('failed','cancelled','interrupted'):raise RuntimeError('Synthetic job failed: '+str(row[0]))
                        if row and row[0]=='succeeded' and row[1]==job_id:
                            completed=True;(shared/'ace-complete').touch();break
                    if obs.poll() is not None:raise RuntimeError('OBS probe stopped before job completed.')
                    time.sleep(.2)
                if not completed:raise RuntimeError('Synthetic job timed out.')
                artifact=data/'music-artifacts'/(job_id+'.wav')
                with wave.open(str(artifact),'rb') as audio:
                    frames=audio.getnframes();rate=audio.getframerate();channels=audio.getnchannels()
                    nonzero=any(audio.readframes(frames))
                if not saw_cuda or frames!=2160000 or rate!=48000 or channels!=2 or not nonzero:
                    raise RuntimeError('CUDA marker or expected generated audio was not confirmed.')
                artifact_sha256=hashlib.sha256(artifact.read_bytes()).hexdigest()
                if obs.wait(timeout=180)!=0:raise RuntimeError('Isolated OBS probe failed.')
                output.seek(0);result=json.load(output);recording=result['obs']['obs_smoke']['integration']
                if recording.get('time_namespace')!=os.stat('/proc/self/ns/time').st_ino:
                    raise RuntimeError('Recording clock namespace differs.')
                overlap=[sample for sample in samples if recording['recording_start_monotonic']<=sample[0]<=recording['recording_end_monotonic']]
                if (not result.get('ok') or not recording.get('generated_audio_similarity',{}).get('matched')
                        or (not args.record_new_generated and not overlap)
                        or (args.record_new_generated and (not result.get('new_generated_track_from_shared_dataset')
                            or result.get('generated_audio_reference_sha256') != artifact_sha256))):
                    raise RuntimeError('Audio, recording or GPU overlap was not confirmed: '+json.dumps({'samples':len(samples),'overlap':len(overlap)}))
                print(json.dumps({'ok':True,'single_flatpak_dataset':True,'job_id':job_id,
                    'just_generated_song_recorded':args.record_new_generated,
                    'cuda_diffusion_marker_observed':saw_cuda,'generated_audio':{'frames':frames,'sample_rate':rate,'channels':channels,'nonzero':nonzero,'sha256':artifact_sha256},
                    'gpu_memory_samples_during_confirmed_obs_recording':len(overlap),
                    'first_observed_offset_seconds':round(overlap[0][0]-recording['recording_start_monotonic'],3) if overlap else None,
                    'last_observed_offset_seconds':round(overlap[-1][0]-recording['recording_start_monotonic'],3) if overlap else None,
                    'max_own_model_gpu_bytes_sampled':max((sample[1] for sample in overlap),default=None),
                    'max_own_model_gpu_bytes_during_generation':max((sample[1] for sample in samples),default=None),
                    'sample_delay_seconds':.2,'obs':result},indent=2))
            finally:
                stop(obs);stop_music(watcher)
    finally:pynvml.nvmlShutdown()


if __name__=='__main__':main()
