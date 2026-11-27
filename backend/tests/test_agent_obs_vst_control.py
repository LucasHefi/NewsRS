from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth,client
from test_obs_vst import FakeVstObs, SOURCE_ID

READ='V'*43
WRITE='W'*43


def setup(tmp_path,monkeypatch,obs):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_WRITE_TOKEN',WRITE)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_PORT',str(obs.port));monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_PASSWORD','test-password')
    return client(),TestClient(app,client=('127.0.0.1',1))


def proposal(api):
    data=api.post('/api/v1/obs/vst/inspect',headers=auth(READ),json={'source_name':'Test audio','source_uuid':SOURCE_ID}).json()
    f=data['filters'][0]
    return {'request_id':str(uuid4()),'source_name':data['source_name'],'source_uuid':data['source_uuid'],'filter_name':f['name'],
            'expected_settings_sha256':f['settings_sha256'],'expected_index':f['index'],'expected_enabled':f['enabled'],
            'expected_stream_active':data['stream_active'],'expected_recording_active':data['recording_active'],'enabled':not f['enabled']}


def test_review_idempotency_concurrency_and_restore(tmp_path,monkeypatch):
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);data=proposal(api);url='/api/v1/obs/vst/requests'
        assert api.post(url,headers=auth(READ),json=data).status_code==403
        assert api.get(url+'/'+data['request_id'],headers=auth(WRITE)).status_code==403
        with ThreadPoolExecutor(max_workers=2) as pool:responses=list(pool.map(lambda _:api.post(url,headers=auth(WRITE),json=data),range(2)))
        assert all(x.status_code in (200,409) for x in responses) and any(x.status_code==200 for x in responses)
        request=next(x.json() for x in responses if x.status_code==200)
        assert api.post(url,headers=auth(WRITE),json=data).json()==request and request['status']=='pending'
        assert any(item['kind']=='agent-obs-vst-title' and item['count']==1 for item in ui.get('/api/v1/agent-review-summary').json()['counts'])
        assert request['snapshot']['plugin']=='compressor.so' and 'private-state' not in str(request)
        assert api.post(url,headers=auth(WRITE),json={**data,'enabled':True}).status_code==409
        execute=url+'/'+data['request_id']+'/execute'
        assert api.post(execute,headers=auth(WRITE)).status_code==409
        assert 'SetSourceFilterEnabled' not in obs.requests
        assert ui.post('/api/v1/agent-obs-vst/requests/'+data['request_id']+'/accept').json()['status']=='approved'
        result=api.post(execute,headers=auth(WRITE)).json();assert result['status']=='completed' and result['result']=='changed'
        assert obs.enabled is False and obs.requests.count('SetSourceFilterEnabled')==1
        assert not any(item['kind']=='agent-obs-vst-title' for item in ui.get('/api/v1/agent-review-summary').json()['counts'])
        assert api.post(execute,headers=auth(WRITE)).json()==result
        assert api.get(url+'/'+data['request_id'],headers=auth(READ)).json()==result
        archive=tmp_path/'backup.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert api.get(url+'/'+data['request_id'],headers=auth(READ)).json()==result
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:db.execute("UPDATE agent_obs_vst_requests SET input_json='{}'")
        with pytest.raises(BackupError):create_backup(tmp_path/'restored',tmp_path/'bad.zip')
        api.close();ui.close()


def test_changed_context_policy_and_connection_never_issue_command(tmp_path,monkeypatch):
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);base='/api/v1/obs/vst/requests'
        first=proposal(api);assert api.post(base,headers=auth(WRITE),json=first).json()['status']=='pending'
        assert ui.post('/api/v1/agent-obs-vst/requests/'+first['request_id']+'/accept').status_code==200
        obs.stream=True
        result=api.post(base+'/'+first['request_id']+'/execute',headers=auth(WRITE)).json()
        assert result['status']=='completed' and result['result']=='conflict' and obs.enabled
        obs.stream=False
        second=proposal(api);assert api.post(base,headers=auth(WRITE),json=second).status_code==200
        assert ui.post('/api/v1/agent-obs-vst/requests/'+second['request_id']+'/accept').status_code==200
        assert ui.put('/api/v1/agent-obs-vst/settings',json={'mode':'direct','expected_revision':1}).status_code==200
        assert api.post(base+'/'+second['request_id']+'/execute',headers=auth(WRITE)).status_code==409
        third=proposal(api);assert api.post(base,headers=auth(WRITE),json=third).json()['status']=='approved'
        monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_PASSWORD','different')
        assert api.post(base+'/'+third['request_id']+'/execute',headers=auth(WRITE)).status_code==409
        assert 'SetSourceFilterEnabled' not in obs.requests
        api.close();ui.close()


def test_disconnected_write_is_uncertain_and_never_repeated(tmp_path,monkeypatch):
    with FakeVstObs(disconnect=True) as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);data=proposal(api);base='/api/v1/obs/vst/requests'
        assert api.post(base,headers=auth(WRITE),json=data).status_code==200
        assert ui.post('/api/v1/agent-obs-vst/requests/'+data['request_id']+'/accept').status_code==200
        url=base+'/'+data['request_id']+'/execute';result=api.post(url,headers=auth(WRITE)).json()
        assert result['status']=='uncertain' and result['result'] is None
        assert api.post(url,headers=auth(WRITE)).json()==result
        assert obs.requests.count('SetSourceFilterEnabled')==1
        api.close();ui.close()


def test_unchanged_request_records_result_without_sending_toggle(tmp_path,monkeypatch):
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);data=proposal(api);data['enabled']=data['expected_enabled']
        base='/api/v1/obs/vst/requests'
        assert api.post(base,headers=auth(WRITE),json=data).status_code==200
        assert ui.post('/api/v1/agent-obs-vst/requests/'+data['request_id']+'/accept').status_code==200
        result=api.post(base+'/'+data['request_id']+'/execute',headers=auth(WRITE)).json()
        assert result['status']=='completed' and result['result']=='unchanged'
        assert 'SetSourceFilterEnabled' not in obs.requests
        api.close();ui.close()


def test_approved_receipt_cannot_be_retargeted_or_rebound(tmp_path,monkeypatch):
    import json
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);data=proposal(api);base='/api/v1/obs/vst/requests'
        assert api.post(base,headers=auth(WRITE),json=data).status_code==200
        assert ui.post('/api/v1/agent-obs-vst/requests/'+data['request_id']+'/accept').status_code==200
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            row=db.execute('SELECT input_json FROM agent_obs_vst_requests WHERE id=?',(data['request_id'],)).fetchone()
            altered=json.loads(row[0]);altered['enabled']=True
            db.execute('UPDATE agent_obs_vst_requests SET input_json=? WHERE id=?',(json.dumps(altered,sort_keys=True,separators=(',',':'),ensure_ascii=True),data['request_id']))
        assert api.post(base+'/'+data['request_id']+'/execute',headers=auth(WRITE)).status_code==409
        assert 'SetSourceFilterEnabled' not in obs.requests
        api.close();ui.close()


def test_approved_receipt_cannot_move_to_copied_dataset(tmp_path,monkeypatch):
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);data=proposal(api);base='/api/v1/obs/vst/requests'
        assert api.post(base,headers=auth(WRITE),json=data).status_code==200
        assert ui.post('/api/v1/agent-obs-vst/requests/'+data['request_id']+'/accept').status_code==200
        copied=tmp_path/'copied';copied.mkdir()
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as source, sqlite3.connect(copied/'newsrs.sqlite3') as target:
            source.backup(target)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(copied))
        assert api.post(base+'/'+data['request_id']+'/execute',headers=auth(WRITE)).status_code==409
        assert 'SetSourceFilterEnabled' not in obs.requests
        api.close();ui.close()


def test_restore_previous_schema(tmp_path,monkeypatch):
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs)
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy')
            db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0107_agent_job_cancellations'")
        archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0107_agent_job_cancellations');restore_backup(archive,tmp_path/'restored')
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
            assert db.execute('SELECT count(*) FROM agent_obs_vst_requests').fetchone()==(0,)
        api.close();ui.close()


def test_restore_expires_pending_and_marks_claimed_unknown(tmp_path,monkeypatch):
    from newsrs import agent_obs_vst_control
    from newsrs.db import create_sqlite_engine
    from sqlalchemy.orm import Session
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);base='/api/v1/obs/vst/requests'
        pending=proposal(api);claimed=proposal(api)
        assert api.post(base,headers=auth(WRITE),json=pending).status_code==200
        assert api.post(base,headers=auth(WRITE),json=claimed).status_code==200
        assert ui.post('/api/v1/agent-obs-vst/requests/'+claimed['request_id']+'/accept').status_code==200
        engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
        try:
            with Session(engine) as session:
                receipt,yes,_,_=agent_obs_vst_control.claim(claimed['request_id'],session)
                assert yes and receipt.status=='running'
            archive=tmp_path/'running.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
            with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
                states=dict(db.execute('SELECT id,status FROM agent_obs_vst_requests'))
            assert states=={pending['request_id']:'expired',claimed['request_id']:'uncertain'}
            assert 'SetSourceFilterEnabled' not in obs.requests
        finally:engine.dispose();api.close();ui.close()


def test_real_mcp_with_lost_result_and_local_approval(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    backend=Path(__file__).resolve().parents[1]
    with FakeVstObs() as obs:
        _,ui=setup(tmp_path,monkeypatch,obs)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        flag=tmp_path/'committed'
        bootstrap='''import os,sys,time
from pathlib import Path
from newsrs import agent_obs_vst_control
original=agent_obs_vst_control.finish
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():flag.write_text('committed');time.sleep(2)
 return result
agent_obs_vst_control.finish=delayed
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
        env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_OBS_VST_READ_TOKEN=READ,NEWSRS_AGENT_OBS_VST_WRITE_TOKEN=WRITE,
            NEWSRS_AGENT_OBS_VST_PORT=str(obs.port),NEWSRS_AGENT_OBS_VST_PASSWORD='test-password',NEWSRS_TEST_COMMITTED=str(flag))
        process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs/vst/sources',headers=auth(READ)),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
                env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_VST_READ_TOKEN':READ,'NEWSRS_AGENT_OBS_VST_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_VST_READ,OBS_VST_WRITE'})
            async def exercise():
                async with Client(params) as mcp:
                    listed={t.name:t for t in (await mcp.list_tools()).tools}
                    assert listed['request_obs_vst_toggle'].annotations.read_only_hint is False
                    assert listed['execute_obs_vst_toggle'].annotations.destructive_hint is True
                    inspection=await mcp.call_tool('inspect_obs_vst_source',{'source_name':'Test audio','source_uuid':SOURCE_ID})
                    assert not inspection.is_error
                    state=inspection.structured_content;f=state['filters'][0]
                    data={'request_id':str(uuid4()),'source_name':state['source_name'],'source_uuid':state['source_uuid'],'filter_name':f['name'],
                        'expected_settings_sha256':f['settings_sha256'],'expected_index':f['index'],'expected_enabled':f['enabled'],
                        'expected_stream_active':state['stream_active'],'expected_recording_active':state['recording_active'],'enabled':False}
                    submitted=await mcp.call_tool('request_obs_vst_toggle',{'request':data})
                    assert not submitted.is_error and submitted.structured_content['status']=='pending'
                    assert (await mcp.call_tool('execute_obs_vst_toggle',{'request_id':data['request_id']})).is_error
                    assert ui.post('/api/v1/agent-obs-vst/requests/'+data['request_id']+'/accept').json()['status']=='approved'
                    pending=asyncio.create_task(mcp.call_tool('execute_obs_vst_toggle',{'request_id':data['request_id']}))
                    for _ in range(100):
                        if flag.exists():break
                        await asyncio.sleep(.05)
                    else:raise AssertionError('Execution not committed')
                    pending.cancel()
                    try:await pending
                    except asyncio.CancelledError:pass
                    found=await mcp.call_tool('get_obs_vst_request',{'request_id':data['request_id']})
                    assert not found.is_error and found.structured_content['status']=='completed' and found.structured_content['result']=='changed'
                    replay=await mcp.call_tool('execute_obs_vst_toggle',{'request_id':data['request_id']})
                    assert not replay.is_error and replay.structured_content==found.structured_content
                    assert obs.requests.count('SetSourceFilterEnabled')==1 and obs.enabled is False
            asyncio.run(exercise())
        finally:
            process.terminate();stdout,stderr=process.communicate(timeout=10);ui.close()
        assert READ not in stdout+stderr and WRITE not in stdout+stderr and 'test-password' not in stdout+stderr
