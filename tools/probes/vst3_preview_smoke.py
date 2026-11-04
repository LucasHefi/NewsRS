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
from uuid import uuid4

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend/tests'))
from test_job_queue import fixture_queue
from newsrs.job_queue import JobSpec
from newsrs.main import app
import newsrs


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-preview',action='store_true')
    parser.add_argument('--render-library',action='store_true')
    parser.add_argument('--test-parameters',action='store_true')
    parser.add_argument('--test-chain',action='store_true')
    parser.add_argument('--expected-backend-root',type=Path)
    parser.add_argument('--host',type=Path,required=True);parser.add_argument('--host-sha256',required=True)
    parser.add_argument('--plugin',type=Path,required=True);parser.add_argument('--plugin-sha256',required=True)
    args=parser.parse_args()
    if not args.run_synthetic_preview:parser.error('Explicit --run-synthetic-preview is required.')
    if args.test_chain and (not args.render_library or not args.test_parameters):
        parser.error('--test-chain requires --render-library and --test-parameters.')
    if args.expected_backend_root and not Path(newsrs.__file__).resolve().is_relative_to(args.expected_backend_root.resolve(strict=True)):
        parser.error('Loaded backend is not from the expected package.')
    host=args.host.resolve(strict=True);plugin=args.plugin.resolve(strict=True)
    binary=plugin/'Contents/x86_64-linux'/f'{plugin.stem}.so'
    if sha(host)!=args.host_sha256 or sha(binary)!=args.plugin_sha256:parser.error('Fixture hash mismatch.')
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-e2e-') as directory:
        root=Path(directory);scratch=root/'scratch';scratch.mkdir()
        old_temp=tempfile.tempdir;tempfile.tempdir=str(scratch)
        try:
            copied_host=root/'test-host';shutil.copyfile(host,copied_host);copied_host.chmod(0o500)
            copied_plugin=root/plugin.name;shutil.copytree(plugin,copied_plugin,symlinks=True)
            data_dir=root/'data';data_dir.mkdir(mode=0o700)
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
                        if scan.status_code!=200:raise RuntimeError('Scan failed: '+str(scan.status_code)+' '+scan.text[:200])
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
                        parameter_test=None
                        if args.test_parameters:
                            selected=client.post('/api/v1/vst3/parameters',json={**scan_data,'class_id':cid,'snapshot_signature':found['snapshot_signature']})
                            if selected.status_code!=200:raise RuntimeError('Parameter scan failed: '+str(selected.status_code)+' '+selected.text[:200])
                            values=selected.json()['parameters']
                            gain=[value for value in values if value['id']==536350147 and value['editable']]
                            bypass=[value for value in values if value['id']==490312032 and value['editable']]
                            if len(gain)!=1 or len(bypass)!=1:raise RuntimeError('Expected test parameters unavailable.')
                            configured={**preview,'parameters':[{'id':gain[0]['id'],'value':0.6}]}
                            adjusted=client.post('/api/v1/vst3/preview',json=configured)
                            if adjusted.status_code!=200:raise RuntimeError('Configured preview failed: '+str(adjusted.status_code)+' '+adjusted.text[:200])
                            adjusted_digest=hashlib.sha256(adjusted.content).hexdigest()
                            if adjusted_digest in (original,preview_digest):raise RuntimeError('Changing gain did not change the synthetic output.')
                            bad=client.post('/api/v1/vst3/preview',json={**preview,'parameters':[{'id':bypass[0]['id'],'value':0.5}]})
                            if bad.status_code!=409:raise RuntimeError('Invalid discrete value was accepted.')
                            preview=configured
                            parameter_test={'parameter_count':len(values),'class_id':cid,'changed_parameter_id':gain[0]['id'],
                                'configured_sha256':adjusted_digest,'different_from_default':True,'invalid_discrete_rejected':True}
                        if setup.get('/api/v1/playlist').json()['entries'] or setup.get(f'/api/v1/tracks/{job.id}/decisions').json()[0]['decision']!='approved':
                            raise RuntimeError('Preview changed playlist or approval.')
                        rendered = None
                        if args.render_library:
                            request={**preview,'request_id':str(uuid4())}
                            saved=client.post('/api/v1/vst3/render',json=request)
                            if saved.status_code!=200:raise RuntimeError('Library render failed: '+str(saved.status_code)+' '+saved.text[:200])
                            record=saved.json();derived=record['artifact_id'];output=assets/f'{derived}.wav'
                            if (record['status']!='draft' or record['source_artifact_id']!=job.id or
                                record['class_id']!=cid or sha(output)==original or sha(source)!=original):
                                raise RuntimeError('Library render provenance or audio mismatch.')
                            if args.test_parameters and record['parameters']!=preview['parameters']:
                                raise RuntimeError('Library render did not preserve parameter provenance.')
                            if client.post('/api/v1/vst3/render',json=request).json()['artifact_id']!=derived:
                                raise RuntimeError('Identical request produced a second copy.')
                            if args.test_parameters and client.post('/api/v1/vst3/render',json={**request,'parameters':[{'id':gain[0]['id'],'value':0.7}]}).status_code!=409:
                                raise RuntimeError('Changed settings were accepted for the same request.')
                            if setup.post(f'/api/v1/tracks/{derived}/decisions',json={'decision':'approved','expected_sequence':0}).status_code!=201:
                                raise RuntimeError('Derived copy approval failed.')
                            played=derived; chain_test=None
                            if args.test_chain:
                                second_class='647370206B763136732020206B626272'
                                if sum(1 for item in found['classes'] if item['class_id']==second_class)!=1:
                                    raise RuntimeError('Second test class is unavailable.')
                                second_request={**preview,'artifact_id':derived,'expected_decision_sequence':1,
                                                'request_id':str(uuid4()),'class_id':second_class,'parameters':[]}
                                second=client.post('/api/v1/vst3/render',json=second_request)
                                if second.status_code!=200:raise RuntimeError('Second real VST3 stage failed: '+str(second.status_code)+' '+second.text[:200])
                                played=second.json()['artifact_id'];second_file=assets/f'{played}.wav'
                                if sha(second_file)==sha(output) or second.json()['source_artifact_id']!=derived:
                                    raise RuntimeError('Second stage audio or provenance was not changed.')
                                if setup.post(f'/api/v1/tracks/{played}/decisions',json={'decision':'approved','expected_sequence':0}).status_code!=201:
                                    raise RuntimeError('Second VST3 copy could not be approved.')
                                chain=next(t for t in setup.get('/api/v1/tracks').json() if t['id']==played)['vst3_chain']
                                if [x['artifact_id'] for x in chain]!=[derived,played]:raise RuntimeError('Wrong VST3 chain order.')
                                if [x['class_id'] for x in chain]!=[cid,second_class]:raise RuntimeError('Wrong effect class order.')
                                chain_test={'stages':len(chain),'classes':[cid,second_class],
                                    'second_sha256':sha(second_file),'second_differs_from_first':True,'order_verified':True}
                            entry=setup.post('/api/v1/playlist/entries',json={'artifact_id':played,'expected_revision':0})
                            if entry.status_code!=201:raise RuntimeError('Derived copy could not be added to playlist.')
                            entry_id=entry.json()['entries'][0]['id']
                            if setup.get(f'/api/v1/playlist/entries/{entry_id}/audio').status_code!=200:
                                raise RuntimeError('Derived copy was not playable through playlist.')
                            metadata=copied_plugin/'Contents/Resources/moduleinfo.json'
                            with metadata.open('ab') as changed:changed.write(b' ')
                            if client.post('/api/v1/vst3/preview',json=preview).status_code!=409:
                                raise RuntimeError('Changed plugin snapshot was accepted.')
                            if setup.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code!=201:
                                raise RuntimeError('Source revocation failed.')
                            if setup.get(f'/api/v1/playlist/entries/{entry_id}/audio').status_code!=409:
                                raise RuntimeError('Derived copy remained playable after source revocation.')
                            rendered={'derived_sha256':sha(output),'draft_then_approved':True,'playlist_audio_available':True,
                                'source_revocation_blocks_audio':True,'request_idempotent':True,'source_unchanged':sha(source)==original,
                                'chain':chain_test}
                        if not args.render_library:
                            metadata=copied_plugin/'Contents/Resources/moduleinfo.json'
                            with metadata.open('ab') as changed:changed.write(b' ')
                            if client.post('/api/v1/vst3/preview',json=preview).status_code!=409:
                                raise RuntimeError('Changed plugin snapshot was accepted.')
                        if list(scratch.iterdir()):raise RuntimeError('Temporary preview or snapshot remained.')
                        print(json.dumps({'ok':True,'synthetic_track_frames':frames,'class_count':len(found['classes']),
                            'class_verified':True,'preview_changed_audio':True,'input_unchanged':True,
                            'approval_and_playlist_unchanged':True,'changed_plugin_rejected':True,'temporary_files_cleaned':True,
                            'source_sha256':original,'preview_sha256':preview_digest,
                            'library_render':rendered,
                            'parameter_test':parameter_test,
                            'backend_root_checked':bool(args.expected_backend_root),
                            'clipped_samples':int(response.headers['x-newsrs-clipped-samples']), 'latency_samples':latency,
                            'system_configuration_changed':False},indent=2))
                    finally:client.close()
                finally:engine.dispose()
        finally:tempfile.tempdir=old_temp


if __name__=='__main__':main()
