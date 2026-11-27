import asyncio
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

@pytest.fixture
def case(prepared,tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_VST3_RENDER_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_VST3_RENDER_EXECUTE_TOKEN',EXECUTE)
    local,ui,track,data,*_=prepared
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:digest=db.execute('SELECT sha256 FROM music_artifacts WHERE id=?',(track,)).fetchone()[0]
    proposal={'request_id':str(uuid4()),'artifact_id':track,'expected_decision_sequence':1,'expected_source_sha256':digest,
        'host_path':data['host_path'],'plugin_path':data['plugin_path'],'snapshot_signature':data['snapshot_signature'],
        'class_id':data['class_id'].upper(),'parameters':[],'tail_seconds':0,'expected_policy_revision':0}
    return local,ui,client(),proposal

def test_review_render_and_idempotency(case):
    local,ui,agent,p=case;base='/api/v1/vst3-render';target=base+'/requests/'+p['request_id']
    assert agent.post(base+'/requests',json=p,headers=auth(READ)).status_code==403
    asked=agent.post(base+'/requests',json=p,headers=auth(EXECUTE));assert asked.status_code==200,asked.text
    assert asked.json()['status']=='pending' and asked.json()['source']['sha256']==p['expected_source_sha256']
    detail='/api/v1/agent-vst3-render/requests/'+p['request_id']
    observed=local.get(detail);assert observed.json()==asked.json() and observed.headers['cache-control']=='private, no-store'
    assert local.get('/api/v1/agent-vst3-render/requests/'+str(uuid4())).status_code==404
    assert local.get('/api/v1/agent-vst3-render/requests/not-a-uuid').status_code==422
    assert agent.post(target+'/execute',headers=auth(EXECUTE)).status_code==409
    assert local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept').json()['status']=='approved'
    response=agent.post(target+'/execute',headers=auth(EXECUTE));assert response.status_code==200,response.text
    result=response.json();assert result['status']=='completed' and result['result']['status']=='draft'
    assert result['result']['source_artifact_id']==p['artifact_id'] and result['result']['snapshot_signature']==p['snapshot_signature']
    assert local.get(detail).json()==result
    assert agent.post(target+'/execute',headers=auth(EXECUTE)).json()==result
    assert agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).json()==result
    assert len(ui.get('/api/v1/tracks').json())==2
    assert ui.get('/api/v1/playlist').json()['entries']==[]

def test_stale_approval_and_policy_are_refused(case):
    local,ui,agent,p=case;base='/api/v1/vst3-render'
    assert agent.post(base+'/requests',json={**p,'expected_source_sha256':'0'*64},headers=auth(EXECUTE)).status_code==409
    assert agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).json()['status']=='pending'
    assert ui.post('/api/v1/tracks/'+p['artifact_id']+'/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
    assert local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept').status_code==409
    assert local.put('/api/v1/agent-vst3-render/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    assert agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()['status']=='expired'

def test_changed_source_hash_before_publication_is_refused(case,monkeypatch,tmp_path):
    local,ui,agent,p=case;base='/api/v1/vst3-render'
    agent.post(base+'/requests',json=p,headers=auth(EXECUTE));local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept')
    original=vst3_api._render_to_library
    def altered(data,request,response,session,**kwargs):
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute('UPDATE music_artifacts SET sha256=? WHERE id=?',('0'*64,p['artifact_id']))
        session.expire_all();return original(data,request,response,session,**kwargs)
    monkeypatch.setattr(vst3_api,'_render_to_library',altered)
    result=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()
    assert result['status']=='failed' and result['error_code']=='render_rejected'
    assert len(ui.get('/api/v1/tracks').json())==1

def test_interrupted_publication_is_reported_and_not_replayed(case,monkeypatch):
    local,ui,agent,p=case;base='/api/v1/vst3-render'
    agent.post(base+'/requests',json=p,headers=auth(EXECUTE));local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept')
    original=vst3_api.os.link
    monkeypatch.setattr(vst3_api.os,'link',lambda *_args,**_kwargs:(_ for _ in ()).throw(OSError('simulated failure')))
    response=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE));assert response.status_code==200,response.text
    result=response.json();assert result['status']=='uncertain' and result['recovery_state']=='candidate'
    assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()==result
    monkeypatch.setattr(vst3_api.os,'link',original)
    recovered=local.post('/api/v1/vst3/recovery/'+p['request_id']+'/recover',json={'confirmed':True});assert recovered.status_code==200,recovered.text
    checked=agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()
    assert checked['status']=='completed' and checked['result']['artifact_id']==recovered.json()['artifact_id']


def test_backup_preserves_completed_and_expires_pending(case,tmp_path,monkeypatch):
    local,ui,agent,p=case;base='/api/v1/vst3-render'
    agent.post(base+'/requests',json=p,headers=auth(EXECUTE));local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept')
    result=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json();assert result['status']=='completed'
    pending={**p,'request_id':str(uuid4())};agent.post(base+'/requests',json=pending,headers=auth(EXECUTE))
    archive=tmp_path/'render.zip';backup_bundle.create_backup(tmp_path,archive)
    dest=tmp_path/'restored';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()==result
    assert agent.get(base+'/requests/'+pending['request_id'],headers=auth(READ)).json()['status']=='expired'
    assert (dest/'music-artifacts'/(result['result']['artifact_id']+'.wav')).exists()

def test_previous_0084_migrates_and_restores(case,tmp_path,monkeypatch):
    local,ui,agent,p=case
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('DROP TABLE agent_vst3_recovery_requests');db.execute('DROP TABLE agent_vst3_recovery_policy');db.execute('DROP TABLE agent_vst3_render_requests');db.execute('DROP TABLE agent_vst3_render_policy');db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0084_agent_vst3_scan'")
    archive=tmp_path/'old.zip';backup_bundle.create_backup(tmp_path,archive,source_schema='0084_agent_vst3_scan')
    from newsrs.migrate import upgrade_database
    upgrade_database(tmp_path/'newsrs.sqlite3')
    dest=tmp_path/'old-restored';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert local.get('/api/v1/agent-vst3-render/settings').json()=={'revision':0,'mode':'review'}
    with sqlite3.connect(dest/'newsrs.sqlite3') as db:assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'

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
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/vst3-render/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VST3_RENDER_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_RENDER_EXECUTE_TOKEN':EXECUTE,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_RENDER_READ,VST3_RENDER_EXECUTE'})
        async def scenario():
            async with Client(params) as mcp:
                asked=await mcp.call_tool('request_vst3_render',{'data':p});assert not asked.is_error,asked
                assert asked.structured_content['status']=='pending'
                accepted=local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept');assert accepted.status_code==200,accepted.text
                result=await mcp.call_tool('execute_vst3_render',{'request_id':p['request_id']});assert not result.is_error,result
                value=result.structured_content;assert value['status']=='completed',value
                assert (await mcp.call_tool('get_vst3_render',{'request_id':p['request_id']})).structured_content==value
                assert value['result']['status']=='draft' and value['result']['source_artifact_id']==p['artifact_id']
                again=await mcp.call_tool('execute_vst3_render',{'request_id':p['request_id']});assert again.structured_content==value
                return value['result']['artifact_id']
        artifact=asyncio.run(scenario())
        assert (tmp_path/'music-artifacts'/(artifact+'.wav')).exists()
        assert len(ui.get('/api/v1/tracks').json())==2 and ui.get('/api/v1/playlist').json()['entries']==[]
    finally:service.terminate();service.wait(timeout=10)


def test_changed_source_during_render_does_not_publish(case,monkeypatch,tmp_path):
    local,ui,agent,p=case;base='/api/v1/vst3-render';agent.post(base+'/requests',json=p,headers=auth(EXECUTE))
    local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept')
    original=vst3_api._preview
    def changed(*args,**kwargs):
        result=original(*args,**kwargs)
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute('UPDATE music_artifacts SET sha256=? WHERE id=?',('0'*64,p['artifact_id']))
        args[2].expire_all();return result
    monkeypatch.setattr(vst3_api,'_preview',changed)
    result=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()
    assert result['status']=='failed' and result['error_code']=='render_rejected'
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM vst3_publications').fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM vst3_derivations').fetchone()[0]==0

def test_saved_result_reconciles_after_lost_reply(case,monkeypatch):
    local,ui,agent,p=case;base='/api/v1/vst3-render';agent.post(base+'/requests',json=p,headers=auth(EXECUTE))
    local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept');original=vst3_api._render_to_library
    def lost(*args,**kwargs):
        original(*args,**kwargs);raise ConnectionError('simulated lost reply')
    monkeypatch.setattr(vst3_api,'_render_to_library',lost)
    result=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()
    assert result['status']=='completed' and result['result']['status']=='draft'
    assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()==result
    assert len(ui.get('/api/v1/tracks').json())==2

def test_backup_rejects_forged_render_provenance(case,tmp_path):
    import json
    local,ui,agent,p=case;base='/api/v1/vst3-render';agent.post(base+'/requests',json=p,headers=auth(EXECUTE))
    local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept')
    assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()['status']=='completed'
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        raw=db.execute('SELECT result_json FROM agent_vst3_render_requests WHERE id=?',(p['request_id'],)).fetchone()[0]
        value=json.loads(raw);value['clipped_samples']+=1
        db.execute('UPDATE agent_vst3_render_requests SET result_json=? WHERE id=?',(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')),p['request_id']))
    with pytest.raises(backup_bundle.BackupError):backup_bundle.create_backup(tmp_path,tmp_path/'forged.zip')


def test_simultaneous_execute_does_not_start_second_render(case,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    local,ui,agent,p=case;base='/api/v1/vst3-render';target=base+'/requests/'+p['request_id']
    agent.post(base+'/requests',json=p,headers=auth(EXECUTE));local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept')
    entered=threading.Event();release=threading.Event();calls=[];original=vst3_api.render_wav
    def slow(*args,**kwargs):
        calls.append(1);entered.set();assert release.wait(10);return original(*args,**kwargs)
    monkeypatch.setattr(vst3_api,'render_wav',slow)
    def run():return client().post(target+'/execute',headers=auth(EXECUTE))
    with ThreadPoolExecutor(max_workers=2) as pool:
        future=pool.submit(run)
        try:
            assert entered.wait(10)
            second=client().post(target+'/execute',headers=auth(EXECUTE));assert second.status_code==200 and second.json()['status']=='running'
        finally:release.set()
        first=future.result(timeout=20)
    assert first.status_code==200 and first.json()['status']=='completed' and calls==[1]


def test_direct_mode_preserves_requested_parameters(case):
    local,ui,agent,p=case;base='/api/v1/vst3-render'
    assert local.put('/api/v1/agent-vst3-render/settings',json={'mode':'direct','expected_revision':0}).json()=={'revision':1,'mode':'direct'}
    assert agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).status_code==409
    p.update(expected_policy_revision=1,parameters=[{'id':4294967295,'value':0.75}])
    assert agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).json()['status']=='approved'
    result=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()
    assert result['status']=='completed' and result['result']['parameters']==p['parameters']


def test_later_matching_local_publication_reconciles_failed_receipt(case,monkeypatch):
    from fastapi import HTTPException
    local,ui,agent,p=case;base='/api/v1/vst3-render';agent.post(base+'/requests',json=p,headers=auth(EXECUTE))
    local.post('/api/v1/agent-vst3-render/requests/'+p['request_id']+'/accept')
    original=vst3_api._render_to_library
    def blocked(*_args,**_kwargs):raise HTTPException(409,'simulated busy publisher')
    monkeypatch.setattr(vst3_api,'_render_to_library',blocked)
    assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()['status']=='failed'
    monkeypatch.setattr(vst3_api,'_render_to_library',original)
    data={key:value for key,value in p.items() if key not in ('expected_policy_revision','expected_source_sha256')}
    saved=local.post('/api/v1/vst3/render',json={**data,'confirmed':True});assert saved.status_code==200,saved.text
    result=agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()
    assert result['status']=='completed' and result['result']['artifact_id']==saved.json()['artifact_id']
