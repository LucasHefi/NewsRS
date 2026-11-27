import asyncio
import base64
from hashlib import sha256
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import backup_bundle,vst3_api
from test_agent_audio_api import auth,client
from test_vst3_preview import prepared

READ='r'*43
EXECUTE='e'*43
AUDIO='a'*43
CLEANUP='c'*43

@pytest.fixture
def case(prepared,tmp_path,monkeypatch):
    for scope,token in [('READ',READ),('EXECUTE',EXECUTE),('AUDIO',AUDIO),('CLEANUP',CLEANUP)]:monkeypatch.setenv('NEWSRS_AGENT_VST3_PREVIEW_'+scope+'_TOKEN',token)
    local,ui,track,data,*_=prepared
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:digest=db.execute('SELECT sha256 FROM music_artifacts WHERE id=?',(track,)).fetchone()[0]
    p={'request_id':str(uuid4()),'artifact_id':track,'expected_decision_sequence':1,'expected_source_sha256':digest,'host_path':data['host_path'],'plugin_path':data['plugin_path'],'snapshot_signature':data['snapshot_signature'],'class_id':data['class_id'].upper(),'parameters':[],'tail_seconds':0,'expected_policy_revision':0}
    return local,ui,client(),p

def ready(case):
    local,ui,agent,p=case;base='/api/v1/vst3-preview';asked=agent.post(base+'/requests',json=p,headers=auth(EXECUTE));assert asked.status_code==200,asked.text
    assert asked.json()['status']=='pending'
    assert local.post('/api/v1/agent-vst3-preview/requests/'+p['request_id']+'/accept').json()['status']=='approved'
    response=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE));assert response.status_code==200,response.text
    assert response.json()['status']=='ready',response.text
    return response.json()

def test_preview_parts_scopes_and_no_library_copy(case,tmp_path):
    local,ui,agent,p=case;base='/api/v1/vst3-preview';target=base+'/requests/'+p['request_id']
    assert agent.post(base+'/requests',json=p,headers=auth(READ)).status_code==403
    result=ready(case);assert agent.post(target+'/execute',headers=auth(EXECUTE)).json()==result
    detail='/api/v1/agent-vst3-preview/requests/'+p['request_id']
    observed=local.get(detail);assert observed.json()==result and observed.headers['cache-control']=='private, no-store'
    assert local.get('/api/v1/agent-vst3-preview/requests/'+str(uuid4())).status_code==404
    assert local.get('/api/v1/agent-vst3-preview/requests/not-a-uuid').status_code==422
    assert agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).json()==result
    assert agent.get(target+'/chunk',headers=auth(READ)).status_code==403
    assert agent.post(target+'/cleanup',headers=auth(CLEANUP)).status_code==409
    one=agent.get(target+'/chunk?length=8',headers=auth(AUDIO));assert one.status_code==200,one.text
    assert agent.get(target+'/chunk?offset=8',headers=auth(AUDIO)).status_code==422
    assert agent.get(target+'/chunk?offset=8&expected_sha256='+'0'*64,headers=auth(AUDIO)).status_code==409
    two=agent.get(target+'/chunk',params={'offset':8,'expected_sha256':result['result']['sha256']},headers=auth(AUDIO)).json()
    audio=base64.b64decode(one.json()['base64'])+base64.b64decode(two['base64'])
    assert sha256(audio).hexdigest()==result['result']['sha256'] and audio[:4]==b'RIFF'
    assert audio==(tmp_path/'music-artifacts'/(p['artifact_id']+'.wav')).read_bytes()
    assert len(ui.get('/api/v1/tracks').json())==1 and ui.get('/api/v1/playlist').json()['entries']==[]

def test_revoked_or_changed_source_blocks_audio(case):
    local,ui,agent,p=case;ready(case);target='/api/v1/vst3-preview/requests/'+p['request_id']
    assert ui.post('/api/v1/tracks/'+p['artifact_id']+'/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
    assert agent.get(target+'/chunk',headers=auth(AUDIO)).status_code==409

def test_source_changes_during_read_do_not_escape(case,monkeypatch):
    from newsrs import agent_vst3_preview
    local,ui,agent,p=case;ready(case);original=agent_vst3_preview._open_verified
    def changed(*args):
        result=original(*args)
        assert ui.post('/api/v1/tracks/'+p['artifact_id']+'/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
        return result
    monkeypatch.setattr(agent_vst3_preview,'_open_verified',changed)
    assert agent.get('/api/v1/vst3-preview/requests/'+p['request_id']+'/chunk',headers=auth(AUDIO)).status_code==409

def test_expiration_cleanup_and_tampering(case,tmp_path,monkeypatch):
    from newsrs import agent_vst3_preview
    local,ui,agent,p=case;ready(case);target='/api/v1/vst3-preview/requests/'+p['request_id'];path=tmp_path/'vst3-previews'/(p['request_id']+'.wav')
    original=path.read_bytes();path.write_bytes(original[:-1]+bytes([original[-1]^1]));assert agent.get(target+'/chunk',headers=auth(AUDIO)).status_code==409
    stamp=time.time();monkeypatch.setattr(agent_vst3_preview.time,'time',lambda:stamp+3601)
    assert agent.get(target,headers=auth(READ)).json()['status']=='expired'
    retained=agent.post(target+'/cleanup',headers=auth(CLEANUP)).json();assert retained['cleanup_status']=='retained' and path.exists()
    path.write_bytes(original)
    assert agent.post(target+'/cleanup',headers=auth(CLEANUP)).json()['cleanup_status']=='retained' and path.exists()
    path.unlink()  # Deliberate manual cleanup of the changed file.
    removed=agent.post(target+'/cleanup',headers=auth(CLEANUP)).json();assert removed['cleanup_status']=='removed' and not path.exists()
    assert agent.post(target+'/cleanup',headers=auth(CLEANUP)).json()==removed

def test_backup_restores_metadata_but_expires_audio(case,tmp_path,monkeypatch):
    local,ui,agent,p=case;result=ready(case);target='/api/v1/vst3-preview/requests/'+p['request_id']
    archive=tmp_path/'preview.zip';backup_bundle.create_backup(tmp_path,archive)
    destination=tmp_path/'restored';backup_bundle.restore_backup(archive,destination);monkeypatch.setenv('NEWSRS_DATA_DIR',str(destination))
    restored=agent.get(target,headers=auth(READ)).json();assert restored['status']=='expired' and restored['result']==result['result']
    assert agent.get(target+'/chunk',headers=auth(AUDIO)).status_code==409
    assert agent.post(target+'/cleanup',headers=auth(CLEANUP)).json()['cleanup_status']=='removed'
    assert not (destination/'vst3-previews'/(p['request_id']+'.wav')).exists()

def test_previous_0086_migrates_and_restores(case,tmp_path,monkeypatch):
    from newsrs.migrate import upgrade_database
    local,ui,agent,p=case
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0086_agent_vst3_recovery'")
    archive=tmp_path/'old.zip';backup_bundle.create_backup(tmp_path,archive,source_schema='0086_agent_vst3_recovery')
    upgrade_database(tmp_path/'newsrs.sqlite3')
    dest=tmp_path/'old-restored';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert local.get('/api/v1/agent-vst3-preview/settings').json()=={'revision':0,'mode':'review'}
    with sqlite3.connect(dest/'newsrs.sqlite3') as db:assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'


def test_tampered_source_same_size_blocks_audio(case,tmp_path):
    local,ui,agent,p=case;ready(case);path=tmp_path/'music-artifacts'/(p['artifact_id']+'.wav');old=path.read_bytes()
    path.write_bytes(old[:-1]+bytes([old[-1]^1]))
    assert agent.get('/api/v1/vst3-preview/requests/'+p['request_id']+'/chunk',headers=auth(AUDIO)).status_code==409

def test_source_change_after_verification_is_rejected(case,tmp_path,monkeypatch):
    from newsrs import agent_vst3_preview
    local,ui,agent,p=case;ready(case);original=agent_vst3_preview._open_artifact
    def changed(*args,**kwargs):
        result=original(*args,**kwargs);path=tmp_path/'music-artifacts'/(p['artifact_id']+'.wav');data=path.read_bytes();path.write_bytes(data[:-1]+bytes([data[-1]^1]));return result
    monkeypatch.setattr(agent_vst3_preview,'_open_artifact',changed)
    assert agent.get('/api/v1/vst3-preview/requests/'+p['request_id']+'/chunk',headers=auth(AUDIO)).status_code==409

def test_real_stdio_mcp_with_compiled_synthetic_effect(case,tmp_path):
    from newsrs.vst3_snapshot import stage_vst3
    local,ui,agent,p=case;host=os.environ.get('NEWSRS_TEST_VST3_HOST');plugin=os.environ.get('NEWSRS_TEST_VST3_PLUGIN')
    if not host or not plugin:pytest.skip('Compiled synthetic VST3 fixture not configured')
    with stage_vst3(host,plugin) as snapshot:signature=snapshot['signature']
    p.update(host_path=host,plugin_path=plugin,snapshot_signature=signature,class_id='4E5253544553544C4154454E43593031')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/vst3-preview/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VST3_PREVIEW_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_PREVIEW_EXECUTE_TOKEN':EXECUTE,'NEWSRS_AGENT_VST3_PREVIEW_AUDIO_TOKEN':AUDIO,'NEWSRS_AGENT_VST3_PREVIEW_CLEANUP_TOKEN':CLEANUP,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_PREVIEW_READ,VST3_PREVIEW_EXECUTE,VST3_PREVIEW_AUDIO,VST3_PREVIEW_CLEANUP'})
        async def scenario():
            async with Client(params) as mcp:
                asked=await mcp.call_tool('request_vst3_preview',{'data':p});assert not asked.is_error,asked
                assert asked.structured_content['status']=='pending'
                assert local.post('/api/v1/agent-vst3-preview/requests/'+p['request_id']+'/accept').json()['status']=='approved'
                result=await mcp.call_tool('execute_vst3_preview',{'request_id':p['request_id']});assert not result.is_error,result
                value=result.structured_content;assert value['status']=='ready',value
                assert (await mcp.call_tool('get_vst3_preview',{'request_id':p['request_id']})).structured_content==value
                output=bytearray();offset=0;digest=value['result']['sha256']
                while offset is not None:
                    args={'request_id':p['request_id'],'offset':offset,'length':64}
                    if offset:args['expected_sha256']=digest
                    chunk=await mcp.call_tool('read_vst3_preview_chunk',args);assert not chunk.is_error,chunk
                    output.extend(base64.b64decode(chunk.structured_content['base64']));offset=chunk.structured_content['next_offset']
                assert output[:4]==b'RIFF' and sha256(output).hexdigest()==digest
                again=await mcp.call_tool('execute_vst3_preview',{'request_id':p['request_id']});assert again.structured_content==value
                # Age only the disposable receipt to exercise expiry and verified cleanup.
                import json
                with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
                    row=db.execute('SELECT result_json FROM agent_vst3_preview_requests WHERE id=?',(p['request_id'],)).fetchone()
                    meta=json.loads(row[0]);meta['created_at']-=3601;meta['expires_at']-=3601
                    db.execute('''UPDATE agent_vst3_preview_requests SET created_at=created_at-3601, expires_at=expires_at-3601,
                               started_at=started_at-3601, resolved_at=resolved_at-3601, result_json=? WHERE id=?''',
                               (json.dumps(meta),p['request_id']))
                cleaned=await mcp.call_tool('cleanup_vst3_preview',{'request_id':p['request_id']})
                assert not cleaned.is_error and cleaned.structured_content['status']=='expired'
                assert cleaned.structured_content['cleanup_status']=='removed'
                assert not (tmp_path/'vst3-previews'/(p['request_id']+'.wav')).exists()
        asyncio.run(scenario())
        assert len(ui.get('/api/v1/tracks').json())==1 and ui.get('/api/v1/playlist').json()['entries']==[]
    finally:service.terminate();service.wait(timeout=10)


def test_expired_cleanup_discovery_and_lazy_cleanup(case,tmp_path,monkeypatch):
    from newsrs import agent_vst3_preview
    local,ui,agent,p=case;ready(case);base='/api/v1/vst3-preview';path=tmp_path/'vst3-previews'/(p['request_id']+'.wav')
    stamp=time.time();monkeypatch.setattr(agent_vst3_preview.time,'time',lambda:stamp+3601)
    pending=agent.get(base+'/cleanup-pending',headers=auth(READ)).json()['items'];assert [x['id'] for x in pending]==[p['request_id']]
    assert local.get('/api/v1/agent-vst3-preview/cleanup-pending').json()['items'][0]['id']==p['request_id']
    p2={**p,'request_id':str(uuid4())};result=ready((local,ui,agent,p2));assert result['status']=='ready' and not path.exists()
    assert agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()['cleanup_status']=='removed'

def test_identical_foreign_replacement_is_never_cleaned(case,tmp_path,monkeypatch):
    from newsrs import agent_vst3_preview
    local,ui,agent,p=case;ready(case);target='/api/v1/vst3-preview/requests/'+p['request_id'];path=tmp_path/'vst3-previews'/(p['request_id']+'.wav')
    data=path.read_bytes();path.rename(path.with_name('manually-moved.wav'));path.write_bytes(data);path.chmod(0o600)
    stamp=time.time();monkeypatch.setattr(agent_vst3_preview.time,'time',lambda:stamp+3601)
    result=agent.post(target+'/cleanup',headers=auth(CLEANUP)).json()
    assert result['status']=='expired' and result['cleanup_status']=='retained' and path.read_bytes()==data


def test_replacement_during_publish_is_not_claimed(case,tmp_path,monkeypatch):
    from newsrs import agent_vst3_preview
    local,ui,agent,p=case; original=agent_vst3_preview.os.link
    def replaced(src,dst,**kwargs):
        original(src,dst,**kwargs)
        path=tmp_path/'vst3-previews'/dst
        data=path.read_bytes();path.unlink();path.write_bytes(data);path.chmod(0o600)
    monkeypatch.setattr(agent_vst3_preview.os,'link',replaced)
    base='/api/v1/vst3-preview/requests';assert agent.post(base,headers=auth(EXECUTE),json=p).json()['status']=='pending'
    assert local.post('/api/v1/agent-vst3-preview/requests/'+p['request_id']+'/accept').json()['status']=='approved'
    result=agent.post(base+'/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()
    assert result['status']=='uncertain' and result['result'] is None
    assert (tmp_path/'vst3-previews'/(p['request_id']+'.wav')).exists()
