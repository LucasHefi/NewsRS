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
RECOVER='v'*43
DISCARD='d'*43

@pytest.fixture
def case(prepared,monkeypatch):
    for scope,token in [('RECOVERY_READ',READ),('RECOVER',RECOVER),('DISCARD',DISCARD)]:monkeypatch.setenv('NEWSRS_AGENT_VST3_'+scope+'_TOKEN',token)
    local,ui,track,data,*_=prepared
    return local,ui,client(),track,data

def interrupted(case,monkeypatch):
    local,_,_,_,data=case;target=str(uuid4());original=vst3_api.os.link
    monkeypatch.setattr(vst3_api.os,'link',lambda *_a,**_k:(_ for _ in ()).throw(OSError('simulated')))
    try:assert local.post('/api/v1/vst3/render',json={**data,'request_id':target}).status_code==409
    finally:monkeypatch.setattr(vst3_api.os,'link',original)
    return target

def proposal(agent,target,action='recover'):
    context=agent.get('/api/v1/vst3-recovery/contexts/'+target,headers=auth(READ));assert context.status_code==200,context.text
    return {'request_id':str(uuid4()),'target_id':target,'action':action,'expected_context_sha256':context.json()['context_sha256'],'expected_policy_revision':0}

def test_review_recover_and_independent_permissions(case,monkeypatch):
    local,ui,agent,track,_=case;target=interrupted(case,monkeypatch);base='/api/v1/vst3-recovery'
    page=agent.get(base+'/publications',headers=auth(READ));assert page.status_code==200 and page.json()['items'][0]['request_id']==target
    p=proposal(agent,target)
    assert agent.post(base+'/recover',json=p,headers=auth(DISCARD)).status_code==403
    asked=agent.post(base+'/recover',json=p,headers=auth(RECOVER));assert asked.status_code==200,asked.text
    assert asked.json()['status']=='pending' and asked.json()['context']['file_state']=='candidate'
    detail=local.get('/api/v1/agent-vst3-recovery/requests/'+p['request_id'])
    assert detail.json()==asked.json() and detail.headers['cache-control']=='private, no-store'
    assert local.get('/api/v1/agent-vst3-recovery/requests/'+str(uuid4())).status_code==404
    assert agent.post(base+'/recover/'+p['request_id']+'/execute',headers=auth(RECOVER)).status_code==409
    assert local.post('/api/v1/agent-vst3-recovery/requests/'+p['request_id']+'/accept').json()['status']=='approved'
    assert agent.post(base+'/discard/'+p['request_id']+'/execute',headers=auth(DISCARD)).status_code==403
    done=agent.post(base+'/recover/'+p['request_id']+'/execute',headers=auth(RECOVER));assert done.status_code==200,done.text
    value=done.json();assert value['status']=='completed' and value['result']['state']=='saved'
    assert local.get('/api/v1/agent-vst3-recovery/requests/'+p['request_id']).json()==value
    assert agent.post(base+'/recover/'+p['request_id']+'/execute',headers=auth(RECOVER)).json()==value
    assert agent.post(base+'/recover',json=p,headers=auth(RECOVER)).json()==value
    tracks=ui.get('/api/v1/tracks').json();assert len(tracks)==2 and next(x for x in tracks if x['id']!=track)['status']=='draft'
    assert ui.get('/api/v1/playlist').json()['entries']==[]

def test_discard_and_snapshot_change_refused(case,monkeypatch,tmp_path):
    local,ui,agent,track,_=case;target=interrupted(case,monkeypatch);base='/api/v1/vst3-recovery';p=proposal(agent,target,'discard')
    assert agent.post(base+'/discard',json=p,headers=auth(DISCARD)).json()['status']=='pending'
    stage=tmp_path/'music-artifacts'/('.vst3-'+target+'.tmp')
    with stage.open('ab') as output:output.write(b'x')
    assert local.post('/api/v1/agent-vst3-recovery/requests/'+p['request_id']+'/accept').status_code==409
    assert stage.exists() and len(ui.get('/api/v1/tracks').json())==1
    assert local.post('/api/v1/agent-vst3-recovery/requests/'+p['request_id']+'/reject').json()['status']=='rejected'
    with stage.open('r+b') as output:output.truncate(stage.stat().st_size-1)
    p2=proposal(agent,target,'discard');agent.post(base+'/discard',json=p2,headers=auth(DISCARD))
    local.post('/api/v1/agent-vst3-recovery/requests/'+p2['request_id']+'/accept')
    result=agent.post(base+'/discard/'+p2['request_id']+'/execute',headers=auth(DISCARD)).json()
    assert result['status']=='completed' and result['result']['state']=='discarded' and not stage.exists()
    assert agent.post(base+'/discard/'+p2['request_id']+'/execute',headers=auth(DISCARD)).json()==result

def test_lost_reply_reconciles_saved_but_discard_stays_uncertain(case,monkeypatch,tmp_path):
    from newsrs import vst3_publication
    local,ui,agent,track,_=case;base='/api/v1/vst3-recovery';target=interrupted(case,monkeypatch);p=proposal(agent,target)
    agent.post(base+'/recover',json=p,headers=auth(RECOVER));local.post('/api/v1/agent-vst3-recovery/requests/'+p['request_id']+'/accept')
    original=vst3_publication.publish
    def lost(*args,**kwargs):original(*args,**kwargs);raise OSError('lost result')
    monkeypatch.setattr(vst3_publication,'publish',lost)
    result=agent.post(base+'/recover/'+p['request_id']+'/execute',headers=auth(RECOVER)).json()
    assert result['status']=='completed' and result['result']['state']=='saved' and result['result']['recovered'] is None
    monkeypatch.setattr(vst3_publication,'publish',original)
    target2=interrupted(case,monkeypatch);p2=proposal(agent,target2,'discard');agent.post(base+'/discard',json=p2,headers=auth(DISCARD));local.post('/api/v1/agent-vst3-recovery/requests/'+p2['request_id']+'/accept')
    original_discard=vst3_publication.discard
    def lost_discard(*args,**kwargs):original_discard(*args,**kwargs);raise OSError('lost discard result')
    monkeypatch.setattr(vst3_publication,'discard',lost_discard)
    result2=agent.post(base+'/discard/'+p2['request_id']+'/execute',headers=auth(DISCARD)).json()
    assert result2['status']=='uncertain' and result2['result'] is None
    assert agent.post(base+'/discard/'+p2['request_id']+'/execute',headers=auth(DISCARD)).json()==result2
    assert not (tmp_path/'music-artifacts'/('.vst3-'+target2+'.tmp')).exists()


def test_backup_restores_completed_and_expires_other_requests(case,monkeypatch,tmp_path):
    local,ui,agent,track,_=case;base='/api/v1/vst3-recovery'
    target=interrupted(case,monkeypatch);p=proposal(agent,target)
    agent.post(base+'/recover',json=p,headers=auth(RECOVER));local.post('/api/v1/agent-vst3-recovery/requests/'+p['request_id']+'/accept')
    saved=agent.post(base+'/recover/'+p['request_id']+'/execute',headers=auth(RECOVER)).json();assert saved['status']=='completed' and saved['result']['recovered'] is True
    target2=interrupted(case,monkeypatch);pending=proposal(agent,target2,'discard');running=proposal(agent,target2,'recover')
    agent.post(base+'/discard',json=pending,headers=auth(DISCARD));agent.post(base+'/recover',json=running,headers=auth(RECOVER))
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute("UPDATE agent_vst3_recovery_requests SET status='running',started_at=created_at WHERE id=?",(running['request_id'],))
    archive=tmp_path/'recovery.zip';backup_bundle.create_backup(tmp_path,archive)
    dest=tmp_path/'restored';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()==saved
    assert agent.get(base+'/requests/'+pending['request_id'],headers=auth(READ)).json()['status']=='expired'
    assert agent.get(base+'/requests/'+running['request_id'],headers=auth(READ)).json()['status']=='uncertain'
    assert (dest/'music-artifacts'/(saved['result']['artifact_id']+'.wav')).exists()

def test_old_0085_migration_and_restore(case,tmp_path,monkeypatch):
    from newsrs.migrate import upgrade_database
    local,ui,agent,track,_=case
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('DROP TABLE agent_vst3_recovery_requests');db.execute('DROP TABLE agent_vst3_recovery_policy');db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0085_agent_vst3_render'")
    archive=tmp_path/'old.zip';backup_bundle.create_backup(tmp_path,archive,source_schema='0085_agent_vst3_render')
    upgrade_database(tmp_path/'newsrs.sqlite3')
    dest=tmp_path/'old-restored';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert local.get('/api/v1/agent-vst3-recovery/settings/recover').json()=={'revision':0,'mode':'review'}
    with sqlite3.connect(dest/'newsrs.sqlite3') as db:assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'

def test_real_stdio_mcp_recover_and_discard(case,monkeypatch):
    local,ui,agent,track,_=case;base='/api/v1/vst3-recovery';targets=[interrupted(case,monkeypatch),interrupted(case,monkeypatch)]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}{base}/policy/recover',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VST3_RECOVERY_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_RECOVER_TOKEN':RECOVER,'NEWSRS_AGENT_VST3_DISCARD_TOKEN':DISCARD,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_RECOVERY_READ,VST3_RECOVER,VST3_DISCARD'})
        async def scenario():
            async with Client(params) as mcp:
                listing=await mcp.call_tool('list_vst3_pending_publications',{});assert not listing.is_error and len(listing.structured_content['items'])==2,listing
                for target,action in zip(targets,('recover','discard')):
                    ctx=await mcp.call_tool('get_vst3_recovery_context',{'target_id':target});assert not ctx.is_error,ctx
                    p={'request_id':str(uuid4()),'target_id':target,'action':action,'expected_context_sha256':ctx.structured_content['context_sha256'],'expected_policy_revision':0}
                    asked=await mcp.call_tool('request_vst3_'+action,{'data':p});assert not asked.is_error and asked.structured_content['status']=='pending',asked
                    assert (await mcp.call_tool('get_vst3_recovery_request',{'request_id':p['request_id']})).structured_content==asked.structured_content
                    assert local.post('/api/v1/agent-vst3-recovery/requests/'+p['request_id']+'/accept').json()['status']=='approved'
                    result=await mcp.call_tool('execute_vst3_'+action,{'request_id':p['request_id']});assert not result.is_error,result
                    assert result.structured_content['status']=='completed' and result.structured_content['result']['state']==('saved' if action=='recover' else 'discarded')
                    assert (await mcp.call_tool('get_vst3_recovery_request',{'request_id':p['request_id']})).structured_content==result.structured_content
                    again=await mcp.call_tool('execute_vst3_'+action,{'request_id':p['request_id']});assert again.structured_content==result.structured_content
        asyncio.run(scenario())
        assert len(ui.get('/api/v1/tracks').json())==2 and ui.get('/api/v1/playlist').json()['entries']==[]
    finally:service.terminate();service.wait(timeout=10)


def test_independent_direct_policy_and_stale_execution(case,monkeypatch,tmp_path):
    local,ui,agent,track,_=case;base='/api/v1/vst3-recovery';target=interrupted(case,monkeypatch);p=proposal(agent,target,'discard')
    assert local.put('/api/v1/agent-vst3-recovery/settings/discard',json={'mode':'direct','expected_revision':0}).json()=={'revision':1,'mode':'direct'}
    assert local.get('/api/v1/agent-vst3-recovery/settings/recover').json()=={'revision':0,'mode':'review'}
    assert agent.post(base+'/discard',json=p,headers=auth(DISCARD)).status_code==409
    p['expected_policy_revision']=1
    assert agent.post(base+'/discard',json=p,headers=auth(DISCARD)).json()['status']=='approved'
    stage=tmp_path/'music-artifacts'/('.vst3-'+target+'.tmp')
    with stage.open('ab') as output:output.write(b'x')
    assert agent.post(base+'/discard/'+p['request_id']+'/execute',headers=auth(DISCARD)).status_code==409
    assert stage.exists() and agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()['status']=='approved'


def test_concurrent_recover_and_discard_never_both_execute(case,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from newsrs import vst3_publication
    local,ui,agent,track,_=case;base='/api/v1/vst3-recovery';target=interrupted(case,monkeypatch)
    recover=proposal(agent,target,'recover');discard=proposal(agent,target,'discard')
    agent.post(base+'/recover',json=recover,headers=auth(RECOVER));agent.post(base+'/discard',json=discard,headers=auth(DISCARD))
    for p in (recover,discard):assert local.post('/api/v1/agent-vst3-recovery/requests/'+p['request_id']+'/accept').status_code==200
    entered=threading.Event();release=threading.Event();calls=[];original=vst3_publication.publish
    def slow(*args,**kwargs):calls.append(1);entered.set();assert release.wait(10);return original(*args,**kwargs)
    monkeypatch.setattr(vst3_publication,'publish',slow)
    def run():return client().post(base+'/recover/'+recover['request_id']+'/execute',headers=auth(RECOVER))
    with ThreadPoolExecutor(max_workers=2) as pool:
        future=pool.submit(run)
        try:
            assert entered.wait(10)
            other=client().post(base+'/discard/'+discard['request_id']+'/execute',headers=auth(DISCARD))
            assert other.status_code==409
        finally:release.set()
        first=future.result(timeout=20)
    assert first.status_code==200 and first.json()['result']['state']=='saved' and calls==[1]
    assert client().post(base+'/discard/'+discard['request_id']+'/execute',headers=auth(DISCARD)).status_code in (404,409)
    assert len(ui.get('/api/v1/tracks').json())==2


def test_backup_rejects_forged_saved_provenance(case,monkeypatch,tmp_path):
    import json
    local,ui,agent,track,_=case;base='/api/v1/vst3-recovery';target=interrupted(case,monkeypatch);p=proposal(agent,target)
    agent.post(base+'/recover',json=p,headers=auth(RECOVER));local.post('/api/v1/agent-vst3-recovery/requests/'+p['request_id']+'/accept')
    assert agent.post(base+'/recover/'+p['request_id']+'/execute',headers=auth(RECOVER)).json()['status']=='completed'
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        raw=db.execute('SELECT context_json FROM agent_vst3_recovery_requests WHERE id=?',(p['request_id'],)).fetchone()[0]
        value=json.loads(raw);value['output_sha256']='0'*64
        db.execute('UPDATE agent_vst3_recovery_requests SET context_json=? WHERE id=?',(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')),p['request_id']))
    with pytest.raises(backup_bundle.BackupError):backup_bundle.create_backup(tmp_path,tmp_path/'forged.zip')
