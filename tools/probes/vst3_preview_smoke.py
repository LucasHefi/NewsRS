#!/usr/bin/env python3
"""Opt-in synthetic end-to-end VST3 library preview in disposable data."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import wave

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend/tests'))
from test_job_queue import fixture_queue
from newsrs.job_queue import JobSpec
from newsrs.main import app


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-preview',action='store_true')
    parser.add_argument('--host',type=Path,required=True);parser.add_argument('--host-sha256',required=True)
    parser.add_argument('--plugin',type=Path,required=True);parser.add_argument('--plugin-sha256',required=True)
    args=parser.parse_args()
    if not args.run_synthetic_preview:parser.error('Explicit --run-synthetic-preview is required.')
    host=args.host.resolve(strict=True);plugin=args.plugin.resolve(strict=True)
    binary=plugin/'Contents/x86_64-linux'/f'{plugin.stem}.so'
    if sha(host)!=args.host_sha256 or sha(binary)!=args.plugin_sha256:parser.error('Fixture hash mismatch.')
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-e2e-') as directory:
        root=Path(directory);scratch=root/'scratch';scratch.mkdir()
        old_temp=tempfile.tempdir;tempfile.tempdir=str(scratch)
        try:
            copied_host=root/'test-host';shutil.copyfile(host,copied_host);copied_host.chmod(0o500)
            copied_plugin=root/plugin.name;shutil.copytree(plugin,copied_plugin,symlinks=True)
            data_dir=root/'data';data_dir.mkdir()
            with MonkeyPatch.context() as monkeypatch:
                _,engine,queue,spec,setup,_,_,_,_=fixture_queue(data_dir,monkeypatch)
                try:
                    job,_=queue.enqueue('vst3-test',JobSpec(spec.lyric_revision_id,'yue2','test',5,42))
                    lease=queue.claim();assets=data_dir/'music-artifacts';assets.mkdir(mode=0o700)
                    source=assets/f'{job.id}.wav';frames=48_000*3
                    with wave.open(str(source),'wb') as audio:
                        audio.setparams((2,2,48000,0,'NONE','not compressed'))
                        raw=bytearray()
                        for n in range(frames):
                            raw.extend(struct.pack('<hh',round(.7*32767*math.sin(2*math.pi*440*n/48000)),
                                round(.7*32767*math.sin(2*math.pi*660*n/48000))))
                        audio.writeframes(raw)
                    original=sha(source)
                    queue.finish_artifact(job.id,lease.token,original,{'bytes':source.stat().st_size,
                        'frames':frames,'sample_rate':48000,'channels':2,'sample_width':2})
                    if setup.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'approved','expected_sequence':0}).status_code!=201:
                        raise RuntimeError('Synthetic source was not approved.')
                    client=TestClient(app,client=('127.0.0.1',1))
                    try:
                        scan_data={'host_path':str(copied_host),'plugin_path':str(copied_plugin),'confirmed':True}
                        scan=client.post('/api/v1/vst3/scan',json=scan_data)
                        if scan.status_code!=200:raise RuntimeError('Scan failed: '+str(scan.status_code))
                        found=scan.json();cid='647370206B31732020202020756E7363'
                        if sum(1 for item in found['classes'] if item['class_id']==cid)!=1:raise RuntimeError('Wrong class list.')
                        preview={**scan_data,'artifact_id':job.id,'expected_decision_sequence':1,'class_id':cid,
                                 'snapshot_signature':found['snapshot_signature']}
                        response=client.post('/api/v1/vst3/preview',json=preview)
                        if response.status_code!=200:raise RuntimeError('Preview failed: '+str(response.status_code)+' '+response.text[:200])
                        if response.headers.get('content-type')!='audio/wav' or response.headers.get('x-newsrs-source-artifact')!=job.id:
                            raise RuntimeError('Preview metadata mismatch.')
                        latency = int(response.headers['x-newsrs-latency-samples'])
                        if not 0 <= latency <= 480_000:
                            raise RuntimeError('Preview latency metadata is invalid.')
                        preview_digest=hashlib.sha256(response.content).hexdigest()
                        if preview_digest==original or sha(source)!=original:raise RuntimeError('Input changed or effect did not alter output.')
                        if setup.get('/api/v1/playlist').json()['entries'] or setup.get(f'/api/v1/tracks/{job.id}/decisions').json()[0]['decision']!='approved':
                            raise RuntimeError('Preview changed playlist or approval.')
                        metadata=copied_plugin/'Contents/Resources/moduleinfo.json'
                        with metadata.open('ab') as changed:changed.write(b' ')
                        if client.post('/api/v1/vst3/preview',json=preview).status_code!=409:
                            raise RuntimeError('Changed plugin snapshot was accepted.')
                        if list(scratch.iterdir()):raise RuntimeError('Temporary preview or snapshot remained.')
                        print(json.dumps({'ok':True,'synthetic_track_frames':frames,'class_count':len(found['classes']),
                            'class_verified':True,'preview_changed_audio':True,'input_unchanged':True,
                            'approval_and_playlist_unchanged':True,'changed_plugin_rejected':True,'temporary_files_cleaned':True,
                            'source_sha256':original,'preview_sha256':preview_digest,
                            'clipped_samples':int(response.headers['x-newsrs-clipped-samples']), 'latency_samples':latency,
                            'system_configuration_changed':False},indent=2))
                    finally:client.close()
                finally:engine.dispose()
        finally:tempfile.tempdir=old_temp


if __name__=='__main__':main()
