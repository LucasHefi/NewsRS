#!/usr/bin/env python3
"""Kill a synthetic VST3 publication after linking and recover it as a draft."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
from uuid import uuid4
import wave

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'backend/tests'))
from test_job_queue import fixture_queue
import newsrs
from newsrs.job_queue import JobSpec
from newsrs.main import app


CHILD = r'''
import json,os,signal,sys
from fastapi.testclient import TestClient
from newsrs.main import app
from newsrs import vst3_publication
expected=os.environ.get('NEWSRS_RECOVERY_EXPECT_ROOT')
if expected and not __import__('pathlib').Path(vst3_publication.__file__).resolve().is_relative_to(__import__('pathlib').Path(expected).resolve()):
 raise RuntimeError('Child did not load the expected backend')
original=os.link
def crash(source,target,*args,**kwargs):
 result=original(source,target,*args,**kwargs)
 if isinstance(source,str) and source.startswith('.vst3-') and source.endswith('.tmp'):
  os.kill(os.getpid(),signal.SIGKILL)
 return result
vst3_publication.os.link=crash
client=TestClient(app,client=('127.0.0.1',1234))
client.post('/api/v1/vst3/render',json=json.loads(sys.stdin.read()))
raise RuntimeError('Synthetic child was not stopped')
'''


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-crash',action='store_true')
    parser.add_argument('--host',type=Path,required=True);parser.add_argument('--host-sha256',required=True)
    parser.add_argument('--plugin',type=Path,required=True);parser.add_argument('--plugin-sha256',required=True)
    parser.add_argument('--expected-backend-root',type=Path)
    args=parser.parse_args()
    if not args.run_synthetic_crash:parser.error('Explicit --run-synthetic-crash is required.')
    backend=(args.expected_backend_root or ROOT/'backend').resolve(strict=True)
    if not Path(newsrs.__file__).resolve().is_relative_to(backend):parser.error('Wrong backend loaded.')
    host=args.host.resolve(strict=True);plugin=args.plugin.resolve(strict=True)
    binary=plugin/'Contents/x86_64-linux'/f'{plugin.stem}.so'
    if sha(host)!=args.host_sha256 or sha(binary)!=args.plugin_sha256:parser.error('Fixture hash mismatch.')
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-crash-') as directory:
        root=Path(directory); data=root/'data';data.mkdir(mode=0o700)
        copied_host=root/'test-host';shutil.copyfile(host,copied_host);copied_host.chmod(0o500)
        copied_plugin=root/plugin.name;shutil.copytree(plugin,copied_plugin,symlinks=True)
        with MonkeyPatch.context() as monkeypatch:
            _,engine,queue,spec,setup,_,_,_,_=fixture_queue(data,monkeypatch)
            try:
                job,_=queue.enqueue('vst3-crash-synthetic',JobSpec(spec.lyric_revision_id,'yue2','test',5,42))
                lease=queue.claim();assets=data/'music-artifacts';assets.mkdir(mode=0o700)
                source=assets/f'{job.id}.wav';frames=48000*3
                with wave.open(str(source),'wb') as audio:
                    audio.setparams((2,2,48000,0,'NONE','not compressed'))
                    pcm=b''.join(struct.pack('<hh',round(.7*32767*math.sin(2*math.pi*440*n/48000)),
                        round(.7*32767*math.sin(2*math.pi*660*n/48000))) for n in range(frames))
                    audio.writeframes(pcm)
                source_hash=sha(source)
                queue.finish_artifact(job.id,lease.token,source_hash,{'bytes':source.stat().st_size,'frames':frames,
                    'sample_rate':48000,'channels':2,'sample_width':2})
                if setup.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'approved','expected_sequence':0}).status_code!=201:
                    raise RuntimeError('Synthetic source approval failed.')
                local=TestClient(app,client=('127.0.0.1',1234))
                scan_data={'host_path':str(copied_host),'plugin_path':str(copied_plugin),'confirmed':True}
                scanned=local.post('/api/v1/vst3/scan',json=scan_data)
                if scanned.status_code!=200:raise RuntimeError('Synthetic effect scan failed.')
                class_id='647370206B31732020202020756E7363'
                if sum(1 for item in scanned.json()['classes'] if item['class_id']==class_id)!=1:
                    raise RuntimeError('Synthetic effect class mismatch.')
                request_id=str(uuid4())
                payload={**scan_data,'request_id':request_id,'artifact_id':job.id,'expected_decision_sequence':1,
                    'class_id':class_id,'snapshot_signature':scanned.json()['snapshot_signature']}
                env=os.environ.copy();env['NEWSRS_DATA_DIR']=str(data);env['PYTHONPATH']=str(backend)
                env['NEWSRS_RECOVERY_EXPECT_ROOT']=str(backend)
                child=subprocess.run([sys.executable,'-c',CHILD],input=json.dumps(payload),text=True,env=env,
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
                if child.returncode != -signal.SIGKILL:
                    raise RuntimeError('Synthetic crash did not occur: '+child.stderr[-300:])
                pending=local.get('/api/v1/vst3/render/'+request_id).json()
                if pending.get('state')!='pending' or pending.get('file_state')!='candidate':
                    raise RuntimeError('Interrupted publication not found.')
                recovered=local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True})
                if recovered.status_code!=200 or recovered.json().get('recovered') is not True:
                    raise RuntimeError('Interrupted publication was not recovered.')
                derived=recovered.json()['artifact_id'];output=assets/f'{derived}.wav'
                rows={row['id']:row for row in setup.get('/api/v1/tracks').json()}
                if rows[derived]['status']!='draft' or not rows[derived]['vst3_derivation']['recovered'] or sha(output)==source_hash:
                    raise RuntimeError('Recovered draft or processed audio mismatch.')
                if setup.post(f'/api/v1/tracks/{derived}/decisions',json={'decision':'approved','expected_sequence':0}).status_code!=201:
                    raise RuntimeError('Recovered draft approval failed.')
                entry=setup.post('/api/v1/playlist/entries',json={'artifact_id':derived,'expected_revision':0}).json()['entries'][0]['id']
                if setup.get(f'/api/v1/playlist/entries/{entry}/audio').status_code!=200:
                    raise RuntimeError('Recovered copy is not playable in the playlist.')
                if setup.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code!=201:
                    raise RuntimeError('Synthetic source revocation failed.')
                if setup.get(f'/api/v1/playlist/entries/{entry}/audio').status_code!=409 or sha(source)!=source_hash:
                    raise RuntimeError('Source revocation or source integrity failed.')
                remaining=len(local.get('/api/v1/vst3/recovery').json()['items'])
                if remaining:raise RuntimeError('Recovery record remained after successful publication.')
                print(json.dumps({'ok':True,'synthetic_audio_frames':frames,'host_sha256':args.host_sha256,
                    'plugin_sha256':args.plugin_sha256,'effect_class_id':class_id,'crash':'SIGKILL after linking',
                    'pending_candidate_visible':True,'recovered_draft':True,'recovered_marker':True,
                    'processed_sha256':sha(output),'source_sha256':source_hash,'source_unchanged':True,
                    'approved_playlist_audio':True,'source_revocation_blocks_playlist':True,
                    'remaining_recovery_records':remaining,'packaged_backend':bool(args.expected_backend_root),
                    'system_configuration_changed':False},indent=2))
            finally:engine.dispose()


if __name__=='__main__':
    main()
