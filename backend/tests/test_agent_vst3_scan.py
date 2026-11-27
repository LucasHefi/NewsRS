import asyncio
from contextlib import contextmanager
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
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import backup_bundle,vst3_api
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth,client

READ='r'*43
INSPECT='i'*43
EXECUTE='e'*43
SIGNATURE='a'*64
CLASS='A'*32

@pytest.fixture
def clients(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    for scope,token in [('READ',READ),('INSPECT',INSPECT),('EXECUTE',EXECUTE)]:monkeypatch.setenv('NEWSRS_AGENT_VST3_SCAN_'+scope+'_TOKEN',token)
    upgrade_database(tmp_path/'newsrs.sqlite3')
    return TestClient(app,client=('127.0.0.1',1234)),client()

def proposal(action='classes'):
    return {'request_id':str(uuid4()),'host_path':'/tmp/host','plugin_path':'/tmp/test.vst3','action':action,'class_id':CLASS if action=='parameters' else None,'snapshot_signature':SIGNATURE,'expected_policy_revision':0}

@pytest.fixture
def fake(monkeypatch):
    @contextmanager
    def stage(*_):yield {'host':'/fake/host','plugin':'/fake/plugin','signature':SIGNATURE,'files':2,'entries':3,'bytes':20}
    monkeypatch.setattr(vst3_api,'stage_vst3',stage);monkeypatch.setattr(vst3_api,'_available',lambda:True)
    monkeypatch.setattr(vst3_api,'scan_vst3_classes',lambda *_:[{'class_id':CLASS,'name':'Test','vendor':'Test','version':'1'}])
    monkeypatch.setattr(vst3_api,'scan_vst3_parameters',lambda *_:[{'id':1,'title':'Gain','unit':'','steps':0,'flags':1,'default':.5,'current':.5,'editable':True}])

def test_approval_replay_and_parameters(clients,fake):
    ui,agent=clients;base='/api/v1/vst3-scan';p=proposal()
    assert agent.post(base+'/inspect',json={'host_path':p['host_path'],'plugin_path':p['plugin_path']},headers=auth(READ)).status_code==403
    assert agent.post(base+'/inspect',json={'host_path':p['host_path'],'plugin_path':p['plugin_path']},headers=auth(INSPECT)).json()['snapshot_signature']==SIGNATURE
    first=agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).json();assert first['status']=='pending'
    assert agent.post(base+'/requests',json={**p,'snapshot_signature':'b'*64},headers=auth(EXECUTE)).status_code==409
    assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).status_code==409
    assert ui.post('/api/v1/agent-vst3-scan/requests/'+p['request_id']+'/accept').json()['status']=='approved'
    done=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE));assert done.status_code==200,done.text
    assert done.json()['status']=='completed' and done.json()['result']['classes'][0]['name']=='Test'
    assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()==done.json()
    assert agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).json()==done.json()
    params=proposal('parameters');agent.post(base+'/requests',json=params,headers=auth(EXECUTE))
    ui.post('/api/v1/agent-vst3-scan/requests/'+params['request_id']+'/accept')
    result=agent.post(base+'/requests/'+params['request_id']+'/execute',headers=auth(EXECUTE)).json()
    assert result['status']=='completed' and result['result']['parameters'][0]['editable'] is True

def test_changed_snapshot_policy_and_shared_lock(clients,fake,monkeypatch):
    ui,agent=clients;base='/api/v1/vst3-scan';p=proposal()
    agent.post(base+'/requests',json=p,headers=auth(EXECUTE));ui.post('/api/v1/agent-vst3-scan/requests/'+p['request_id']+'/accept')
    assert vst3_api._scan_lock.acquire(False)
    try:assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).status_code==409
    finally:vst3_api._scan_lock.release()
    @contextmanager
    def changed(*_):yield {'host':'/fake','plugin':'/fake','signature':'b'*64,'files':2,'entries':3,'bytes':20}
    monkeypatch.setattr(vst3_api,'stage_vst3',changed)
    result=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()
    assert result['status']=='failed' and result['error_code']=='changed'
    p2=proposal();agent.post(base+'/requests',json=p2,headers=auth(EXECUTE))
    assert ui.put('/api/v1/agent-vst3-scan/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    assert agent.get(base+'/requests/'+p2['request_id'],headers=auth(READ)).json()['status']=='expired'
    assert agent.post(base+'/requests',json=proposal(),headers=auth(EXECUTE)).status_code==409

def test_restore_expires_open_and_marks_running_uncertain(clients,fake,tmp_path,monkeypatch):
    ui,agent=clients;base='/api/v1/vst3-scan';pending=proposal();running=proposal()
    for p in (pending,running):agent.post(base+'/requests',json=p,headers=auth(EXECUTE))
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute("UPDATE agent_vst3_scan_requests SET status='running',started_at=created_at WHERE id=?",(running['request_id'],))
    archive=tmp_path/'backup.zip';backup_bundle.create_backup(tmp_path,archive)
    destination=tmp_path/'restored';backup_bundle.restore_backup(archive,destination);monkeypatch.setenv('NEWSRS_DATA_DIR',str(destination))
    assert agent.get(base+'/requests/'+pending['request_id'],headers=auth(READ)).json()['status']=='expired'
    assert agent.get(base+'/requests/'+running['request_id'],headers=auth(READ)).json()['status']=='uncertain'

def test_previous_0083_migration_and_restore(clients,tmp_path,monkeypatch):
    ui,agent=clients
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('DROP TABLE agent_vst3_recovery_requests');db.execute('DROP TABLE agent_vst3_recovery_policy');db.execute('DROP TABLE agent_vst3_render_requests');db.execute('DROP TABLE agent_vst3_render_policy');db.execute('DROP TABLE agent_vst3_scan_requests');db.execute('DROP TABLE agent_vst3_scan_policy');db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0083_agent_vst3_settings'")
    archive=tmp_path/'old.zip';backup_bundle.create_backup(tmp_path,archive,source_schema='0083_agent_vst3_settings')
    upgrade_database(tmp_path/'newsrs.sqlite3')
    dest=tmp_path/'old-restored';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert ui.get('/api/v1/agent-vst3-scan/settings').json()=={'revision':0,'mode':'review'}
    with sqlite3.connect(dest/'newsrs.sqlite3') as db:assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'

def test_real_mcp_synthetic_isolated_classes_and_parameters(clients,tmp_path):
    from newsrs.vst3_process import isolation_negative_control
    ui,agent=clients;host=tmp_path/'host';plugin=tmp_path/'fixture.vst3';plugin.write_bytes(b'synthetic fixture')
    host.write_text('''#!/usr/bin/python3\nimport os,struct,sys\nif sys.argv[2]=='--list':\n name=b'Synthetic';vendor=b'Test';version=b'1'\n os.write(1,b'NRSV3L\\x01\\x00'+struct.pack('<I',1)+b'A'*32+b''.join(struct.pack('<I',len(x))+x for x in (name,vendor,version)))\nelif sys.argv[2].startswith('--parameters='):\n title=b'Gain';unit=b''\n os.write(1,b'NRSV3P\\x01\\x00'+struct.pack('<I',1)+struct.pack('<Iiidd',7,0,1,.5,.5)+struct.pack('<I',len(title))+title+struct.pack('<I',0))\n''');host.chmod(0o700)
    if not isolation_negative_control(host,plugin,'--list'):pytest.skip('Required Linux isolation unavailable')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/vst3-scan/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VST3_SCAN_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_SCAN_INSPECT_TOKEN':INSPECT,'NEWSRS_AGENT_VST3_SCAN_EXECUTE_TOKEN':EXECUTE,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_SCAN_READ,VST3_SCAN_INSPECT,VST3_SCAN_EXECUTE'})
        async def scenario():
            async with Client(params) as mcp:
                paths={'host_path':str(host),'plugin_path':str(plugin)}
                inspected=await mcp.call_tool('inspect_vst3_snapshot',{'data':paths});assert not inspected.is_error,inspected
                sig=inspected.structured_content['snapshot_signature']
                for action in ('classes','parameters'):
                    p={'request_id':str(uuid4()),**paths,'action':action,'class_id':CLASS if action=='parameters' else None,'snapshot_signature':sig,'expected_policy_revision':0}
                    asked=await mcp.call_tool('request_vst3_scan',{'data':p});assert not asked.is_error and asked.structured_content['status']=='pending',asked
                    assert ui.post('/api/v1/agent-vst3-scan/requests/'+p['request_id']+'/accept').json()['status']=='approved'
                    result=await mcp.call_tool('execute_vst3_scan',{'request_id':p['request_id']});assert not result.is_error,result
                    value=result.structured_content;assert value['status']=='completed',value
                    assert value['result']['classes'][0]['name']=='Synthetic' if action=='classes' else value['result']['parameters'][0]['title']=='Gain'
                    again=await mcp.call_tool('execute_vst3_scan',{'request_id':p['request_id']});assert again.structured_content==value
        asyncio.run(scenario())
    finally:service.terminate();service.wait(timeout=10)


def test_result_limit_and_restored_completed_result(clients,fake,tmp_path,monkeypatch):
    from newsrs import agent_vst3_scan
    ui,agent=clients;base='/api/v1/vst3-scan';p=proposal()
    agent.post(base+'/requests',json=p,headers=auth(EXECUTE));ui.post('/api/v1/agent-vst3-scan/requests/'+p['request_id']+'/accept')
    result=agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json();assert result['status']=='completed'
    archive=tmp_path/'completed.zip';backup_bundle.create_backup(tmp_path,archive)
    dest=tmp_path/'restored-complete';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()==result
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.setattr(agent_vst3_scan,'MAX_STORED',1)
    p2=proposal();agent.post(base+'/requests',json=p2,headers=auth(EXECUTE));ui.post('/api/v1/agent-vst3-scan/requests/'+p2['request_id']+'/accept')
    limited=agent.post(base+'/requests/'+p2['request_id']+'/execute',headers=auth(EXECUTE)).json()
    assert limited['status']=='failed' and limited['error_code']=='storage_limit' and limited['result'] is None

def test_interrupted_scan_does_not_repeat(clients,fake,tmp_path,monkeypatch):
    from sqlalchemy.orm import Session
    from newsrs import agent_vst3_scan
    from newsrs.db import create_sqlite_engine
    ui,agent=clients;base='/api/v1/vst3-scan';p=proposal();agent.post(base+'/requests',json=p,headers=auth(EXECUTE))
    ui.post('/api/v1/agent-vst3-scan/requests/'+p['request_id']+'/accept')
    calls=[]
    def interrupted(*_):calls.append(1);raise KeyboardInterrupt('simulated process exit')
    monkeypatch.setattr(vst3_api,'scan_vst3_classes',interrupted)
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            with pytest.raises(KeyboardInterrupt):agent_vst3_scan.execute(p['request_id'],session)
        stamp=time.time()-2000
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute("UPDATE agent_vst3_scan_requests SET created_at=?,expires_at=?,started_at=? WHERE id=?",(stamp,stamp+3600,stamp+100,p['request_id']))
        receipt=agent.get(base+'/requests/'+p['request_id'],headers=auth(READ)).json()
        assert receipt['status']=='uncertain'
        assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()==receipt and calls==[1]
    finally:engine.dispose()


def test_real_mcp_compiled_synthetic_vst3_plugin(clients):
    ui,agent=clients;host=os.environ.get('NEWSRS_TEST_VST3_HOST');plugin=os.environ.get('NEWSRS_TEST_VST3_PLUGIN')
    if not host or not plugin:pytest.skip('Compiled synthetic VST3 fixture not configured')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/vst3-scan/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VST3_SCAN_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_SCAN_INSPECT_TOKEN':INSPECT,'NEWSRS_AGENT_VST3_SCAN_EXECUTE_TOKEN':EXECUTE,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_SCAN_READ,VST3_SCAN_INSPECT,VST3_SCAN_EXECUTE'})
        async def scenario():
            async with Client(params) as mcp:
                paths={'host_path':host,'plugin_path':plugin};inspected=await mcp.call_tool('inspect_vst3_snapshot',{'data':paths});assert not inspected.is_error,inspected
                p={'request_id':str(uuid4()),**paths,'action':'classes','class_id':None,'snapshot_signature':inspected.structured_content['snapshot_signature'],'expected_policy_revision':0}
                asked=await mcp.call_tool('request_vst3_scan',{'data':p});assert not asked.is_error,asked
                assert ui.post('/api/v1/agent-vst3-scan/requests/'+p['request_id']+'/accept').json()['status']=='approved'
                result=await mcp.call_tool('execute_vst3_scan',{'request_id':p['request_id']});assert not result.is_error,result
                assert result.structured_content['status']=='completed',result
                assert (await mcp.call_tool('get_vst3_scan',{'request_id':p['request_id']})).structured_content==result.structured_content
                names=[x['name'] for x in result.structured_content['result']['classes']]
                assert 'Synthetic fixed delay' in names
        asyncio.run(scenario())
    finally:service.terminate();service.wait(timeout=10)


def test_backup_rejects_corrupted_scan_result(clients,fake,tmp_path):
    ui,agent=clients;base='/api/v1/vst3-scan';p=proposal();agent.post(base+'/requests',json=p,headers=auth(EXECUTE))
    ui.post('/api/v1/agent-vst3-scan/requests/'+p['request_id']+'/accept')
    assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()['status']=='completed'
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute("UPDATE agent_vst3_scan_requests SET result_json='{}' WHERE id=?",(p['request_id'],))
    with pytest.raises(backup_bundle.BackupError):backup_bundle.create_backup(tmp_path,tmp_path/'corrupt.zip')


def test_direct_mode_uses_expected_policy_revision(clients,fake):
    ui,agent=clients;base='/api/v1/vst3-scan'
    assert ui.put('/api/v1/agent-vst3-scan/settings',json={'mode':'direct','expected_revision':0}).json()=={'revision':1,'mode':'direct'}
    p=proposal();assert agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).status_code==409
    p['expected_policy_revision']=1
    assert agent.post(base+'/requests',json=p,headers=auth(EXECUTE)).json()['status']=='approved'
    assert agent.post(base+'/requests/'+p['request_id']+'/execute',headers=auth(EXECUTE)).json()['status']=='completed'
