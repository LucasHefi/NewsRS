"""Prompt edits retain UI no-op semantics and recoverable receipts."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import sqlite3
import pytest
from newsrs.backup_bundle import create_backup,restore_backup,BackupError
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth
from test_agent_library_edit import setup as library_setup,WRITE_STYLE
READ='p'*43;WRITE='q'*43

def setup(tmp_path,monkeypatch):
    data,ui,agent,style,creation=library_setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_WRITE_TOKEN',WRITE)
    prompt=ui.get('/api/v1/prompts').json()[0]
    return data,ui,agent,style,creation,prompt

def test_noop_replay_concurrency_backup_and_prepared_set(tmp_path,monkeypatch):
    data,ui,agent,style,creation,prompt=setup(tmp_path,monkeypatch)
    try:
        identity=prompt['id'];revision=prompt['current']['id'];url=f'/api/v1/prompts/{identity}/recoverable-edits';request={'request_id':str(uuid4()),'expected_revision_id':revision,'instruction':prompt['current']['instruction']}
        assert agent.post(url,headers=auth(READ),json=request).status_code==403
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:agent.post(url,headers=auth(WRITE),json=request),range(2)))
        assert all(r.status_code==200 for r in results)
        receipt=results[0].json();assert results[1].json()==receipt and receipt['changed'] is False and receipt['result_revision_id']==revision and receipt['sequence']==1
        assert len(ui.get(f'/api/v1/prompts/{identity}/revisions').json())==1
        prepared=ui.post('/api/v1/creation-sets/'+creation['set_id']+'/prepare',json={'expected_revision_id':creation['id']})
        assert prepared.status_code==200 and prepared.json()['prompt']['revision_id']==revision
        path='/api/v1/prompt-edit-receipts/'+request['request_id'];response=agent.get(path,headers=auth(READ));assert response.json()==receipt and response.headers['cache-control']=='private, no-store'
        assert agent.get(path,headers=auth(WRITE)).status_code==403
        assert agent.post(url,headers=auth(WRITE),json={**request,'instruction':'jiné'}).status_code==409
        assert agent.post(url,headers=auth(WRITE),json={**request,'expected_revision_id':str(uuid4())}).status_code==409
        other=ui.post('/api/v1/prompts',json={'name':'druhý','instruction':request['instruction']}).json()
        assert agent.post(f"/api/v1/prompts/{other['id']}/recoverable-edits",headers=auth(WRITE),json={**request,'expected_revision_id':other['current']['id']}).status_code==409
        change={**request,'request_id':str(uuid4()),'instruction':'nový pokyn'};changed=agent.post(url,headers=auth(WRITE),json=change)
        assert changed.status_code==200 and changed.json()['changed'] is True and changed.json()['sequence']==2
        assert agent.post(url,headers=auth(WRITE),json=request).json()==receipt
        assert agent.post(url,headers=auth(WRITE),json={**request,'request_id':str(uuid4())}).status_code==409
        archive=tmp_path/'backup.zip';create_backup(data,archive);restore_backup(archive,tmp_path/'restored');monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.get(path,headers=auth(READ)).json()==receipt
        assert agent.post(url,headers=auth(WRITE),json=request).json()==receipt
    finally:ui.close();agent.close()

def test_concurrent_prompt_changes_only_one_wins(tmp_path,monkeypatch):
    _,ui,agent,_,_,prompt=setup(tmp_path,monkeypatch)
    try:
        url=f"/api/v1/prompts/{prompt['id']}/recoverable-edits";common={'expected_revision_id':prompt['current']['id']}
        requests=[{**common,'request_id':str(uuid4()),'instruction':s} for s in ('první','druhý')]
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda data:agent.post(url,headers=auth(WRITE),json=data),requests))
        assert sorted(r.status_code for r in results)==[200,409]
        assert len(ui.get(f"/api/v1/prompts/{prompt['id']}/revisions").json())==2
    finally:ui.close();agent.close()

def test_migration_restore_0112_preserves_style_receipts(tmp_path,monkeypatch):
    data,ui,agent,style,_,_=setup(tmp_path,monkeypatch)
    try:
        content={k:v for k,v in style.items() if k not in ('id','style_id','sequence','created_at')};body={**content,'request_id':str(uuid4()),'expected_revision_id':style['id']}
        assert agent.post('/api/v1/music/styles/'+style['style_id']+'/recoverable-edits',headers=auth(WRITE_STYLE),json=body).status_code==200
    finally:ui.close();agent.close()
    db=data/'newsrs.sqlite3'
    with sqlite3.connect(db) as c:c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0112_agent_library_edits'")
    archive=tmp_path/'old.zip';create_backup(data,archive,source_schema='0112_agent_library_edits');upgrade_database(db);restore_backup(archive,tmp_path/'restored')
    for path in (db,tmp_path/'restored'/'newsrs.sqlite3'):
        with sqlite3.connect(path) as c:
            assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
            assert c.execute('SELECT count(*) FROM agent_prompt_edit_receipts').fetchone()[0]==0
            assert c.execute('SELECT count(*) FROM agent_style_edit_receipts').fetchone()[0]==1

def test_prompt_receipt_downgrade_guard_and_backup_validation(tmp_path,monkeypatch):
    from alembic import command
    from alembic.config import Config
    from newsrs.db import create_sqlite_engine
    data,ui,agent,_,_,prompt=setup(tmp_path,monkeypatch)
    try:
        body={'request_id':str(uuid4()),'expected_revision_id':prompt['current']['id'],'instruction':'změněný'}
        assert agent.post(f"/api/v1/prompts/{prompt['id']}/recoverable-edits",headers=auth(WRITE),json=body).status_code==200
        engine=create_sqlite_engine(data/'newsrs.sqlite3')
        try:
            with pytest.raises(RuntimeError,match='Cannot discard prompt edit receipts'):
                with engine.begin() as conn:
                    conn.exec_driver_sql('BEGIN IMMEDIATE');config=Config();config.set_main_option('script_location',str(__import__('pathlib').Path(__file__).resolve().parents[1]/'newsrs'/'migrations'));config.attributes['connection']=conn;command.downgrade(config,'0112_agent_library_edits')
        finally:engine.dispose()
        other=ui.post('/api/v1/prompts',json={'name':'jiný','instruction':'x'}).json()
        with sqlite3.connect(data/'newsrs.sqlite3') as c:c.execute('UPDATE agent_prompt_edit_receipts SET result_revision_id=?',(other['current']['id'],))
        assert agent.get('/api/v1/prompt-edit-receipts/'+body['request_id'],headers=auth(READ)).status_code==500
        with pytest.raises((BackupError,RuntimeError)):create_backup(data,tmp_path/'bad.zip')
    finally:ui.close();agent.close()

def test_real_mcp_recovers_prompt_after_interrupted_response(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    data,ui,agent,style,creation,prompt=setup(tmp_path,monkeypatch)
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    code='''from pathlib import Path
import os,sys,time
from newsrs import agent_library_edit
original=agent_library_edit.edit
def delayed(kind,*args,**kwargs):
 result=original(kind,*args,**kwargs)
 marker=Path(os.environ['NEWSRS_TEST_COMMITTED']+'-'+kind)
 if not marker.exists():marker.write_text('committed');time.sleep(2)
 return result
agent_library_edit.edit=delayed
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag),NEWSRS_DATA_DIR=str(data))
    process=subprocess.Popen([sys.executable,'-c',code,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/prompts',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        mcp_env={key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
        mcp_env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_AUDIO_PORT=str(port),NEWSRS_MCP_ALLOWED_SCOPES='PROMPTS,PROMPTS_WRITE')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
        async def exercise():
            async with Client(params) as mcp:
                request={'request_id':str(uuid4()),'expected_revision_id':prompt['current']['id'],'instruction':prompt['current']['instruction']}
                args={'prompt_id':prompt['id'],'data':request}
                pending=asyncio.create_task(mcp.call_tool('edit_prompt_recoverable',args))
                for _ in range(100):
                    if Path(str(flag)+'-prompt').exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Edit did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                found=await mcp.call_tool('get_prompt_edit_receipt',{'request_id':request['request_id']})
                assert not found.is_error and found.structured_content['changed'] is False
                assert found.structured_content['result_revision_id']==prompt['current']['id']
                repeat=await mcp.call_tool('edit_prompt_recoverable',args)
                assert not repeat.is_error and repeat.structured_content==found.structured_content
                conflict=await mcp.call_tool('edit_prompt_recoverable',{**args,'data':{**request,'instruction':'jiné'}})
                assert conflict.is_error
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);ui.close();agent.close()
    assert all(token not in out+err for token in (READ,WRITE))

def test_prompt_edit_rolls_back_revision_when_receipt_cannot_be_saved(tmp_path,monkeypatch):
    from sqlalchemy.orm import Session
    from newsrs import agent_library_edit
    from newsrs.db import create_sqlite_engine
    data,ui,agent,_,_,prompt=setup(tmp_path,monkeypatch)
    engine=create_sqlite_engine(data/'newsrs.sqlite3')
    try:
        request=agent_library_edit.PromptEdit(request_id=str(uuid4()),expected_revision_id=prompt['current']['id'],instruction='nový text')
        def fail(*args,**kwargs):raise RuntimeError('simulated failure')
        monkeypatch.setattr(agent_library_edit,'timestamp',fail)
        with Session(engine) as session:
            with pytest.raises(RuntimeError,match='simulated failure'):agent_library_edit.edit('prompt',prompt['id'],request,session)
        assert [r['id'] for r in ui.get(f"/api/v1/prompts/{prompt['id']}/revisions").json()]==[prompt['current']['id']]
        with sqlite3.connect(data/'newsrs.sqlite3') as db:assert db.execute('SELECT count(*) FROM agent_prompt_edit_receipts').fetchone()[0]==0
    finally:engine.dispose();ui.close();agent.close()

def test_changed_prompt_receipt_rejects_forged_revision_origin(tmp_path,monkeypatch):
    data,ui,agent,_,_,prompt=setup(tmp_path,monkeypatch)
    try:
        request={'request_id':str(uuid4()),'expected_revision_id':prompt['current']['id'],'instruction':'nový text'}
        result=agent.post(f"/api/v1/prompts/{prompt['id']}/recoverable-edits",headers=auth(WRITE),json=request)
        assert result.status_code==200
        with sqlite3.connect(data/'newsrs.sqlite3') as db:db.execute("UPDATE prompt_revisions SET origin='imported' WHERE id=?",(result.json()['result_revision_id'],))
        assert agent.get('/api/v1/prompt-edit-receipts/'+request['request_id'],headers=auth(READ)).status_code==500
        with pytest.raises((BackupError,RuntimeError)):create_backup(data,tmp_path/'bad-origin.zip')
    finally:ui.close();agent.close()
