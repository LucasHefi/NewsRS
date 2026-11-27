from uuid import uuid4
from test_job_queue import fixture_queue
from test_agent_audio_api import auth,client

READ='Q'*43
WRITE='W'*43

def setup(tmp_path,monkeypatch):
    _,engine,_,_,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_SCENES_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_SCENES_WRITE_TOKEN',WRITE)
    return engine,ui,client()

def proposal(revision=0):
    return {'request_id':str(uuid4()),'expected_revision':revision,'name':'Navržená scéna',
            'items':[],'overlays':[],'text_layers':[],'transition':'cut'}

def test_review_policy_replay_conflicts_and_legacy_guard(tmp_path,monkeypatch):
    from newsrs.backup_bundle import create_backup,restore_backup
    engine,ui,agent=setup(tmp_path,monkeypatch)
    try:
        scene_id=str(uuid4());request=proposal();path=f'/api/v1/scenes/{scene_id}/change-requests'
        assert agent.get('/api/v1/scene-library-policy',headers=auth(READ)).json()=={'revision':0,'mode':'review'}
        assert agent.post(path,headers=auth(READ),json=request).status_code==403
        assert agent.post(f'/api/v1/scenes/{scene_id}',headers=auth(WRITE),json={k:v for k,v in request.items() if k not in ('request_id','expected_revision')}|{'confirmed':True}).status_code==409
        first=agent.post(path,headers=auth(WRITE),json=request);assert first.status_code==200,first.text
        receipt=first.json();assert receipt['status']=='pending' and receipt['before'] is None
        assert agent.post(path,headers=auth(WRITE),json=request).json()==receipt
        assert agent.post(path,headers=auth(WRITE),json={**request,'name':'Jiné'}).status_code==409
        assert ui.get(f'/api/v1/visual/scenes/{scene_id}').status_code==404
        accepted=ui.post('/api/v1/agent-scene-library/requests/'+request['request_id']+'/accept')
        assert accepted.status_code==200,accepted.text
        assert accepted.json()['result_revision']==1
        assert agent.get('/api/v1/scene-library-requests/'+request['request_id'],headers=auth(READ)).json()==accepted.json()
        change=proposal(1);change['name']='Změna';new=agent.post(path,headers=auth(WRITE),json=change)
        assert new.status_code==200 and new.json()['before']['name']=='Navržená scéna'
        assert agent.put(f'/api/v1/scenes/{scene_id}',headers=auth(WRITE),json={k:v for k,v in change.items() if k!='request_id'}|{'confirmed':True}).status_code==409
        local=ui.put(f'/api/v1/visual/scenes/{scene_id}',json={k:v for k,v in change.items() if k!='request_id'}|{'name':'Místní změna'})
        assert local.status_code==200
        assert ui.post('/api/v1/agent-scene-library/requests/'+change['request_id']+'/accept').status_code==409
        assert ui.post('/api/v1/agent-scene-library/requests/'+change['request_id']+'/reject').json()['status']=='rejected'
        archive=tmp_path/'scene-review.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.get('/api/v1/scene-library-requests/'+request['request_id'],headers=auth(READ)).json()==accepted.json()
    finally:engine.dispose()

def test_direct_mode_policy_revision_and_concurrent_requests(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    engine,ui,agent=setup(tmp_path,monkeypatch)
    try:
        scene_id=str(uuid4());request=proposal();path=f'/api/v1/scenes/{scene_id}/change-requests'
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda _:agent.post(path,headers=auth(WRITE),json=request),range(2)))
        assert [x.status_code for x in results]==[200,200] and results[0].json()==results[1].json()
        assert ui.put('/api/v1/agent-scene-library/settings',json={'mode':'direct','expected_revision':0}).json()=={'revision':1,'mode':'direct'}
        assert ui.post('/api/v1/agent-scene-library/requests/'+request['request_id']+'/accept').status_code==409
        direct=proposal();direct_id=str(uuid4());response=agent.post(f'/api/v1/scenes/{direct_id}/change-requests',headers=auth(WRITE),json=direct)
        assert response.status_code==200 and response.json()['status']=='accepted'
        assert agent.post(f'/api/v1/scenes/{direct_id}/change-requests',headers=auth(WRITE),json=direct).json()==response.json()
    finally:engine.dispose()

def test_migration_and_backup_validate_scene_content(tmp_path,monkeypatch):
    import sqlite3
    import pytest
    from newsrs.backup_bundle import BackupError,create_backup,restore_backup
    engine,ui,agent=setup(tmp_path,monkeypatch);engine.dispose()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0102_agent_library_creations'")
    old=tmp_path/'old.zip';create_backup(tmp_path,old,source_schema='0102_agent_library_creations');restore_backup(old,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert db.execute('SELECT count(*) FROM agent_scene_library_requests').fetchone()[0]==0
    scene_id=str(uuid4());request=proposal();assert agent.post(f'/api/v1/scenes/{scene_id}/change-requests',headers=auth(WRITE),json=request).status_code==200
    assert ui.post('/api/v1/agent-scene-library/requests/'+request['request_id']+'/accept').status_code==200
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
        db.execute("UPDATE agent_scene_library_requests SET proposal_json=replace(proposal_json,'Navržená scéna','Jiná scéna')")
    with pytest.raises(BackupError):create_backup(tmp_path/'restored',tmp_path/'invalid.zip')

def test_competing_approvals_and_missing_media_fail_atomically(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    engine,ui,agent=setup(tmp_path,monkeypatch)
    try:
        base=ui.post('/api/v1/visual/scenes',json={'name':'Výchozí'}).json();scene_id=base['id']
        one,two=proposal(1),proposal(1);one['name']='Jedna';two['name']='Dvě'
        for request in (one,two):assert agent.post(f'/api/v1/scenes/{scene_id}/change-requests',headers=auth(WRITE),json=request).status_code==200
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda r:ui.post('/api/v1/agent-scene-library/requests/'+r['request_id']+'/accept'),(one,two)))
        assert sorted(r.status_code for r in responses)==[200,409]
        assert ui.get(f'/api/v1/visual/scenes/{scene_id}').json()['revision']==2
        invalid=proposal(2);invalid['items']=[{'asset_id':str(uuid4()),'duration_seconds':10,'fit':'contain','caption':''}]
        assert agent.post(f'/api/v1/scenes/{scene_id}/change-requests',headers=auth(WRITE),json=invalid).status_code==200
        media=ui.get('/api/v1/agent-scene-library/requests/'+invalid['request_id']+'/media')
        assert media.headers['cache-control']=='private, no-store' and media.json()==[{'id':invalid['items'][0]['asset_id'],'title':None,'media_type':None,'file_status':'unknown'}]
        assert ui.post('/api/v1/agent-scene-library/requests/'+invalid['request_id']+'/accept').status_code==409
        assert ui.get(f'/api/v1/visual/scenes/{scene_id}').json()['revision']==2
        assert agent.get('/api/v1/scene-library-requests/'+invalid['request_id'],headers=auth(READ)).json()['status']=='pending'
    finally:engine.dispose()

def test_real_mcp_lost_response_and_user_review(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    engine,ui,_=setup(tmp_path,monkeypatch);backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    script='''import os,time,sys
from pathlib import Path
from newsrs import agent_scene_library
original=agent_scene_library.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():flag.write_text('saved');time.sleep(2)
 return result
agent_scene_library.submit=delayed
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/scene-library-policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_SCENES_TOKEN':READ,'NEWSRS_AGENT_SCENES_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'SCENES,SCENES_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                assert (await mcp.call_tool('get_scene_library_policy',{})).structured_content=={'revision':0,'mode':'review'}
                scene_id=str(uuid4());request=proposal();args={'scene_id':scene_id,'proposal':request}
                pending=asyncio.create_task(mcp.call_tool('request_scene_library_change',args))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Request did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                found=await mcp.call_tool('get_scene_library_request',{'request_id':request['request_id']})
                assert not found.is_error and found.structured_content['status']=='pending'
                assert ui.post('/api/v1/agent-scene-library/requests/'+request['request_id']+'/accept').json()['status']=='accepted'
                repeated=await mcp.call_tool('request_scene_library_change',args)
                assert not repeated.is_error and repeated.structured_content['status']=='accepted'
                saved=ui.get(f'/api/v1/visual/scenes/{scene_id}').json()
                assert saved['revision']==1 and saved['name']==request['name']
        asyncio.run(exercise())
    finally:process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and WRITE not in out+err

def test_review_media_file_metadata_reports_missing_invalid_and_unknown(tmp_path, monkeypatch):
    from test_visual_media import upload
    from newsrs import visual_media
    from fastapi import HTTPException
    engine, ui, agent = setup(tmp_path, monkeypatch)
    try:
        response = upload(ui)
        assert response.status_code == 201, response.text
        asset = response.json(); request = proposal(); scene_id = str(uuid4())
        request['items'] = [{'asset_id': asset['id'], 'duration_seconds': 10, 'fit': 'contain', 'caption': ''}]
        assert agent.post(f'/api/v1/scenes/{scene_id}/change-requests', headers=auth(WRITE), json=request).status_code == 200
        endpoint = '/api/v1/agent-scene-library/requests/' + request['request_id'] + '/media'
        observe = lambda: ui.get(endpoint).json()[0]['file_status']
        assert observe() == 'present'
        path = tmp_path / 'visual-assets' / (asset['id'] + '.bin')
        original = path.read_bytes()
        path.write_bytes(b'x' * len(original))
        # This cheap observation does not claim the bytes or digest are valid.
        assert observe() == 'present'
        path.write_bytes(original + b'x')
        assert observe() == 'invalid'
        path.unlink()
        assert observe() == 'missing'
        path.symlink_to(tmp_path / 'other')
        assert observe() == 'unknown'
        monkeypatch.setattr(visual_media, '_directory', lambda create: (_ for _ in ()).throw(HTTPException(409)))
        assert observe() == 'unknown'
    finally:
        engine.dispose()
