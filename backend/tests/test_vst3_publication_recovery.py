import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from uuid import uuid4

import pytest

from test_vst3_preview import prepared


CHILD = r'''
import json, os, shutil, signal, sys
from contextlib import contextmanager
from pathlib import Path
from fastapi.testclient import TestClient
from newsrs.main import app
from newsrs import vst3_api, vst3_publication
vst3_api._available=lambda: True
@contextmanager
def stage(*_args):
 yield {'host':Path('/fake/host'),'plugin':Path('/fake/effect.vst3'),'signature':'a'*64}
vst3_api.stage_vst3=stage
def render(source,target,**_kwargs):
 shutil.copyfile(source,target)
 return {'clipped_samples':0,'latency_samples':0}
vst3_api.render_wav=render
mode=sys.argv[1]
if mode=='after_link':
 original=os.link
 def crash(*args,**kwargs):
  original(*args,**kwargs)
  os.kill(os.getpid(),signal.SIGKILL)
 vst3_publication.os.link=crash
elif mode=='after_commit':
 def crash(*_args,**_kwargs):os.kill(os.getpid(),signal.SIGKILL)
 vst3_publication._cleanup_committed=crash
elif mode=='partial':
 original=os.write
 def crash(fd,buffer):
  try:path=os.readlink('/proc/self/fd/'+str(fd))
  except OSError:path=''
  if '/music-artifacts/.vst3-' in path:
   original(fd,bytes(buffer)[:8]);os.kill(os.getpid(),signal.SIGKILL)
  return original(fd,buffer)
 vst3_api.os.write=crash
elif mode=='before_stage':
 def crash():os.kill(os.getpid(),signal.SIGKILL)
 vst3_api.folder_fd=crash
else:raise RuntimeError('unknown test mode')
client=TestClient(app,client=('127.0.0.1',1234))
client.post('/api/v1/vst3/render',json=json.loads(sys.stdin.read()))
raise RuntimeError('test process did not stop')
'''


def crash_save(tmp_path, data, mode):
    env=os.environ.copy()
    env['NEWSRS_DATA_DIR']=str(tmp_path)
    env['PYTHONPATH']=str(Path(__file__).resolve().parents[1])
    result=subprocess.run([sys.executable,'-c',CHILD,mode],input=json.dumps(data),text=True,env=env,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
    assert result.returncode == -signal.SIGKILL, result.stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_process_killed_after_link_can_recover_as_unapproved_draft(prepared,tmp_path):
    local,setup,original,data,_,_,_=prepared
    request_id=str(uuid4()); request={**data,'request_id':request_id}
    crash_save(tmp_path,request,'after_link')
    status=local.get('/api/v1/vst3/render/'+request_id)
    assert status.json()=={'request_id':request_id,'state':'pending','file_state':'candidate'}
    assert local.post('/api/v1/vst3/render',json=request).status_code==409
    listing=local.get('/api/v1/vst3/recovery').json()['items']
    assert len(listing)==1 and listing[0]['request_id']==request_id and listing[0]['file_state']=='candidate'
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':False}).status_code==422
    restored=local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True})
    assert restored.status_code==200 and restored.json()['recovered'] is True
    copied=restored.json()['artifact_id']
    row=next(track for track in setup.get('/api/v1/tracks').json() if track['id']==copied)
    assert row['status']=='draft' and row['vst3_derivation']['recovered'] is True
    assert row['vst3_derivation']['source_artifact_id']==original and row['source_current']
    assert setup.get('/api/v1/playlist').json()['entries']==[]
    assert local.get('/api/v1/vst3/render/'+request_id).json()['state']=='saved'
    assert local.get('/api/v1/vst3/recovery').json()['items']==[]
    assert not list((tmp_path/'music-artifacts').glob('.vst3-*.tmp'))


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_crash_after_commit_cleans_only_temporary_link(prepared,tmp_path):
    local,setup,original,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'after_commit')
    saved=local.get('/api/v1/vst3/render/'+request_id).json()
    assert saved['state']=='saved' and saved['status']=='draft'
    copied=saved['artifact_id'];file=tmp_path/'music-artifacts'/f'{copied}.wav'
    before=file.read_bytes()
    assert local.get('/api/v1/vst3/recovery').json()['items'][0]['file_state']=='committed'
    assert setup.post(f'/api/v1/tracks/{copied}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
    cleaned=local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True})
    assert cleaned.status_code==200 and cleaned.json()['state']=='saved'
    assert file.read_bytes()==before and file.stat().st_nlink==1
    assert local.get('/api/v1/vst3/render/'+request_id).json()['status']=='approved'
    assert local.get('/api/v1/vst3/recovery').json()['items']==[]


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_partial_file_is_not_published_and_can_be_explicitly_discarded(prepared,tmp_path):
    local,setup,original,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'partial')
    item=local.get('/api/v1/vst3/recovery').json()['items'][0]
    assert item['file_state']=='needs_review'
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/discard',json={'confirmed':False}).status_code==422
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/discard',json={'confirmed':True}).json()['state']=='discarded'
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()]==[original]
    assert not list((tmp_path/'music-artifacts').glob('.vst3-*.tmp'))


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_crash_before_staging_keeps_only_removable_record(prepared,tmp_path):
    local,setup,original,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'before_stage')
    assert local.get('/api/v1/vst3/render/'+request_id).json()['file_state']=='missing'
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/discard',json={'confirmed':True}).json()['state']=='discarded'
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()]==[original]
    assert not list((tmp_path/'music-artifacts').glob('.vst3-*.tmp'))


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_recovery_refuses_changed_source_and_symlink(prepared,tmp_path):
    local,setup,original,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'after_link')
    assert setup.post(f'/api/v1/tracks/{original}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/discard',json={'confirmed':True}).json()['state']=='discarded'
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()]==[original]
    assert setup.post(f'/api/v1/tracks/{original}/decisions',json={'decision':'approved','expected_sequence':2}).status_code==201
    request_id=str(uuid4());crash_save(tmp_path,{**data,'expected_decision_sequence':3,'request_id':request_id},'partial')
    stage=tmp_path/'music-artifacts'/f'.vst3-{request_id}.tmp'
    stage.unlink();victim=tmp_path/'victim.txt';victim.write_text('untouched');stage.symlink_to(victim)
    assert local.get('/api/v1/vst3/recovery').json()['items'][0]['file_state']=='needs_review'
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/discard',json={'confirmed':True}).status_code==409
    assert victim.read_text()=='untouched' and stage.is_symlink()


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_live_publication_lock_blocks_recovery(prepared,tmp_path):
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from newsrs.vst3_publication import publication_lock
    local,_,_,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'after_link')
    with publication_lock():
        assert local.get('/api/v1/vst3/render/'+request_id).json()['file_state']=='busy'
        assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    remote=TestClient(app,client=('192.0.2.1',42))
    assert remote.get('/api/v1/vst3/recovery').status_code==403
    assert remote.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==403
    assert local.get('/api/v1/vst3/recovery',headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_backup_preserves_pending_record_without_unregistered_audio(prepared,tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from newsrs.backup_bundle import create_backup, restore_backup
    from newsrs.main import app
    local,_,original,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'after_link')
    archive=tmp_path/'pending.zip';create_backup(tmp_path,archive)
    restored=tmp_path/'restored';restore_backup(archive,restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    restored_client=TestClient(app,client=('127.0.0.1',1234))
    status=restored_client.get('/api/v1/vst3/render/'+request_id).json()
    assert status['state']=='pending' and status['file_state']=='missing'
    assert restored_client.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    assert restored_client.post(f'/api/v1/vst3/recovery/{request_id}/discard',json={'confirmed':True}).json()['state']=='discarded'
    assert [item['id'] for item in restored_client.get('/api/v1/tracks').json()]==[original]
    # The restored cleanup does not touch the still-recoverable original data.
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    assert local.get('/api/v1/vst3/render/'+request_id).json()['file_state']=='candidate'


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_replaced_staging_file_cannot_be_registered(prepared,tmp_path,monkeypatch):
    from newsrs import vst3_publication
    local,setup,original,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'partial')
    # Replace the short file with the expected valid bytes, then swap it again
    # after validation but before the database transaction.
    stage=tmp_path/'music-artifacts'/f'.vst3-{request_id}.tmp'
    stage.write_bytes((tmp_path/'music-artifacts'/f'{original}.wav').read_bytes())
    original_approved=vst3_publication.approved_source
    changed=False
    def replace_after_check(*args,**kwargs):
        nonlocal changed
        result=original_approved(*args,**kwargs)
        if not changed:
            changed=True
            size=stage.stat().st_size
            stage.rename(tmp_path/'preserved-stage.wav')
            stage.write_bytes(b'x'*size)
            stage.chmod(0o600)
        return result
    monkeypatch.setattr(vst3_publication,'approved_source',replace_after_check)
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()]==[original]
    assert (tmp_path/'preserved-stage.wav').is_file()


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_changed_candidate_is_neither_registered_nor_deleted(prepared,tmp_path):
    local,setup,original,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'after_link')
    stage=tmp_path/'music-artifacts'/f'.vst3-{request_id}.tmp'
    raw=stage.read_bytes();stage.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/discard',json={'confirmed':True}).status_code==409
    assert stage.exists() and stage.read_bytes()!=raw
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()]==[original]


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process locks and crash recovery')
def test_committed_record_from_backup_cleans_without_deleting_track(prepared,tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from newsrs.backup_bundle import create_backup, restore_backup
    from newsrs.main import app
    local,_,_,data,_,_,_=prepared
    request_id=str(uuid4());crash_save(tmp_path,{**data,'request_id':request_id},'after_commit')
    saved=local.get('/api/v1/vst3/render/'+request_id).json(); copied=saved['artifact_id']
    archive=tmp_path/'committed.zip';create_backup(tmp_path,archive)
    restored=tmp_path/'restored';restore_backup(archive,restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    client=TestClient(app,client=('127.0.0.1',1234))
    assert client.get('/api/v1/vst3/recovery').json()['items'][0]['file_state']=='committed'
    assert client.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).json()['state']=='saved'
    assert (restored/'music-artifacts'/f'{copied}.wav').is_file()
    assert client.get('/api/v1/vst3/recovery').json()['items']==[]
