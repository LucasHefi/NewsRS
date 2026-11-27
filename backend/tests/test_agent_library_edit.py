"""Recoverable edits match UI no-op behavior and preserve immutable receipts."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import sqlite3
import pytest
from fastapi.testclient import TestClient
from newsrs.backup_bundle import create_backup,restore_backup,BackupError
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth,client as agent_client

READ_STYLE='r'*43;WRITE_STYLE='w'*43;READ_SET='s'*43;WRITE_SET='t'*43

def setup(tmp_path,monkeypatch):
    data=tmp_path/'data';data.mkdir(mode=0o700);monkeypatch.setenv('NEWSRS_DATA_DIR',str(data))
    for key,value in [('MUSIC_STYLES',READ_STYLE),('MUSIC_STYLES_WRITE',WRITE_STYLE),('CREATION_SETS',READ_SET),('CREATION_SETS_WRITE',WRITE_SET)]:monkeypatch.setenv('NEWSRS_AGENT_'+key+'_TOKEN',value)
    upgrade_database(data/'newsrs.sqlite3');ui=TestClient(app);agent=agent_client()
    prompt=ui.post('/api/v1/prompts',json={'name':'text','instruction':'vstup'}).json()
    style=ui.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'styl','instruction':'ambient'}).json()
    creation=ui.post('/api/v1/creation-sets',json={'id':str(uuid4()),'name':'sada','prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id']}).json()
    return data,ui,agent,style,creation

@pytest.mark.parametrize('kind',['style','set'])
def test_noop_replay_after_later_edits_and_backup(tmp_path,monkeypatch,kind):
    data,ui,agent,style,creation=setup(tmp_path,monkeypatch)
    try:
        source=style if kind=='style' else creation
        identity=source['style_id' if kind=='style' else 'set_id']
        base='/api/v1/music/styles/' if kind=='style' else '/api/v1/creation-sets/'
        receipts='/api/v1/music/style-edit-receipts/' if kind=='style' else '/api/v1/creation-set-edit-receipts/'
        token=WRITE_STYLE if kind=='style' else WRITE_SET;read=READ_STYLE if kind=='style' else READ_SET
        content={k:v for k,v in source.items() if k not in ('id','style_id','set_id','sequence','created_at')}
        request={**content,'expected_revision_id':source['id'],'request_id':str(uuid4())};url=base+identity+'/recoverable-edits'
        assert agent.post(url,headers=auth(read),json=request).status_code==403
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:agent.post(url,headers=auth(token),json=request),range(2)))
        assert all(r.status_code==200 for r in results)
        receipt=results[0].json();assert results[1].json()==receipt and receipt['changed'] is False and receipt['result_revision_id']==source['id'] and receipt['sequence']==1
        assert len(ui.get(base+identity+'/revisions').json())==1
        prepared=ui.post('/api/v1/creation-sets/'+creation['set_id']+'/prepare',json={'expected_revision_id':creation['id']})
        assert prepared.status_code==200 and prepared.json()['style']['revision_id']==style['id']
        read_result=agent.get(receipts+request['request_id'],headers=auth(read));assert read_result.json()==receipt and read_result.headers['cache-control']=='private, no-store'
        assert agent.get(receipts+request['request_id'],headers=auth(token)).status_code==403
        assert agent.post(url,headers=auth(token),json={**request,'name':'different'}).status_code==409
        assert agent.post(url,headers=auth(token),json={**request,'expected_revision_id':str(uuid4())}).status_code==409
        if kind=='style':
            other=ui.post('/api/v1/music/styles',json={**content,'id':str(uuid4())}).json()
        else:
            other=ui.post('/api/v1/creation-sets',json={**content,'id':str(uuid4())}).json()
        other_id=other['style_id' if kind=='style' else 'set_id']
        assert agent.post(base+other_id+'/recoverable-edits',headers=auth(token),json={**request,'expected_revision_id':other['id']}).status_code==409
        assert agent.post(url,headers=auth(token),json={k:v for k,v in request.items() if k!='description'}).status_code==422
        next_request={**request,'request_id':str(uuid4()),'name':'změněná'}
        changed=agent.post(url,headers=auth(token),json=next_request);assert changed.status_code==200,changed.text
        changed=changed.json();assert changed['changed'] and changed['sequence']==2 and changed['result_revision_id']!=source['id']
        assert agent.post(url,headers=auth(token),json=request).json()==receipt
        assert agent.post(url,headers=auth(token),json={**request,'request_id':str(uuid4())}).status_code==409
        assert len(ui.get(base+identity+'/revisions').json())==2
        archive=tmp_path/'backup.zip';create_backup(data,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.get(receipts+request['request_id'],headers=auth(read)).json()==receipt
        assert agent.post(url,headers=auth(token),json=request).json()==receipt
        assert agent.get(receipts+next_request['request_id'],headers=auth(read)).json()==changed
    finally:ui.close();agent.close()

def test_migration_and_restore_0111_create_empty_receipts(tmp_path,monkeypatch):
    data,ui,agent,_,_=setup(tmp_path,monkeypatch);ui.close();agent.close();db=data/'newsrs.sqlite3'
    with sqlite3.connect(db) as c:
        c.execute('DROP TABLE agent_style_edit_receipts');c.execute('DROP TABLE agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0111_local_player_buffering'")
    archive=tmp_path/'old.zip';create_backup(data,archive,source_schema='0111_local_player_buffering');upgrade_database(db)
    restore_backup(archive,tmp_path/'restored')
    for path in (db,tmp_path/'restored'/'newsrs.sqlite3'):
        with sqlite3.connect(path) as c:
            assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
            assert c.execute('SELECT count(*) FROM agent_style_edit_receipts').fetchone()[0]==0
            assert c.execute('SELECT count(*) FROM agent_set_edit_receipts').fetchone()[0]==0

@pytest.mark.parametrize('kind',['style','set'])
def test_downgrade_refuses_to_discard_edit_receipts(tmp_path,monkeypatch,kind):
    from alembic import command
    from alembic.config import Config
    from newsrs.db import create_sqlite_engine
    data,ui,agent,style,creation=setup(tmp_path,monkeypatch)
    source=style if kind=='style' else creation
    identifier=source['style_id' if kind=='style' else 'set_id']
    content={k:v for k,v in source.items() if k not in ('id','style_id','set_id','sequence','created_at')}
    url=('/api/v1/music/styles/' if kind=='style' else '/api/v1/creation-sets/')+identifier+'/recoverable-edits'
    token=WRITE_STYLE if kind=='style' else WRITE_SET
    try:
        response=agent.post(url,headers=auth(token),json={**content,'request_id':str(uuid4()),'expected_revision_id':source['id']})
        assert response.status_code==200
        engine=create_sqlite_engine(data/'newsrs.sqlite3')
        try:
            with pytest.raises(RuntimeError,match='Cannot discard library edit receipts'):
                with engine.begin() as connection:
                    connection.exec_driver_sql('BEGIN IMMEDIATE')
                    config=Config();config.set_main_option('script_location',str(__import__('pathlib').Path(__file__).resolve().parents[1]/'newsrs'/'migrations'));config.attributes['connection']=connection
                    command.downgrade(config,'0111_local_player_buffering')
        finally:engine.dispose()
        with sqlite3.connect(data/'newsrs.sqlite3') as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
    finally:ui.close();agent.close()

@pytest.mark.parametrize('kind',['style','set'])
def test_concurrent_different_edits_allow_one_winner(tmp_path,monkeypatch,kind):
    _,ui,agent,style,creation=setup(tmp_path,monkeypatch)
    try:
        source=style if kind=='style' else creation
        identifier=source['style_id' if kind=='style' else 'set_id']
        base='/api/v1/music/styles/' if kind=='style' else '/api/v1/creation-sets/'
        token=WRITE_STYLE if kind=='style' else WRITE_SET
        content={k:v for k,v in source.items() if k not in ('id','style_id','set_id','sequence','created_at')}
        requests=[{**content,'name':name,'request_id':str(uuid4()),'expected_revision_id':source['id']} for name in ('První','Druhá')]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda body:agent.post(base+identifier+'/recoverable-edits',headers=auth(token),json=body),requests))
        assert sorted(result.status_code for result in results)==[200,409]
        assert len(ui.get(base+identifier+'/revisions').json())==2
    finally:ui.close();agent.close()

def test_backup_rejects_forged_changed_receipt(tmp_path,monkeypatch):
    data,ui,agent,style,_=setup(tmp_path,monkeypatch)
    try:
        content={k:v for k,v in style.items() if k not in ('id','style_id','sequence','created_at')}
        request={**content,'name':'different','expected_revision_id':style['id'],'request_id':str(uuid4())}
        assert agent.post('/api/v1/music/styles/'+style['style_id']+'/recoverable-edits',headers=auth(WRITE_STYLE),json=request).status_code==200
        other=ui.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'other','instruction':'other'}).json()
        with sqlite3.connect(data/'newsrs.sqlite3') as c:
            c.execute('UPDATE agent_style_edit_receipts SET result_revision_id=?',(other['id'],))
        assert agent.get('/api/v1/music/style-edit-receipts/'+request['request_id'],headers=auth(READ_STYLE)).status_code==500
        with pytest.raises((BackupError,RuntimeError)):create_backup(data,tmp_path/'bad.zip')
    finally:ui.close();agent.close()

@pytest.mark.parametrize('kind',['style','set'])
def test_failed_receipt_does_not_publish_new_revision(tmp_path,monkeypatch,kind):
    from sqlalchemy.orm import Session
    from newsrs import agent_library_edit
    from newsrs.db import create_sqlite_engine
    data,ui,agent,style,creation=setup(tmp_path,monkeypatch)
    engine=create_sqlite_engine(data/'newsrs.sqlite3')
    try:
        source=style if kind=='style' else creation
        identifier=source['style_id' if kind=='style' else 'set_id']
        content={k:v for k,v in source.items() if k not in ('id','style_id','set_id','sequence','created_at')}
        data_type=agent_library_edit.StyleEdit if kind=='style' else agent_library_edit.SetEdit
        request=data_type.model_validate({**content,'name':'nový obsah','request_id':str(uuid4()),'expected_revision_id':source['id']})
        def fail(_value):raise RuntimeError('synthetic receipt failure')
        monkeypatch.setattr(agent_library_edit,'timestamp',fail)
        with Session(engine) as session:
            with pytest.raises(RuntimeError):agent_library_edit.edit(kind,identifier,request,session)
        base='/api/v1/music/styles/' if kind=='style' else '/api/v1/creation-sets/'
        assert [item['id'] for item in ui.get(base+identifier+'/revisions').json()]==[source['id']]
        table='agent_style_edit_receipts' if kind=='style' else 'agent_set_edit_receipts'
        with sqlite3.connect(data/'newsrs.sqlite3') as db:assert db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]==0
    finally:engine.dispose();ui.close();agent.close()

def test_real_mcp_recovers_unchanged_edits_after_interrupted_response(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    data,ui,agent,style,creation=setup(tmp_path,monkeypatch)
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
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/music/styles',headers=auth(READ_STYLE)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        mcp_env={key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
        mcp_env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_AUDIO_PORT=str(port),NEWSRS_MCP_ALLOWED_SCOPES='MUSIC_STYLES,MUSIC_STYLES_WRITE,CREATION_SETS,CREATION_SETS_WRITE')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
        async def exercise():
            async with Client(params) as mcp:
                for kind,source in [('style',style),('set',creation)]:
                    identity=source['style_id' if kind=='style' else 'set_id']
                    fields={k:v for k,v in source.items() if k not in ('id','style_id','set_id','sequence','created_at')}
                    request={**fields,'request_id':str(uuid4()),'expected_revision_id':source['id']}
                    tool='edit_music_style_recoverable' if kind=='style' else 'edit_creation_set_recoverable'
                    get='get_music_style_edit_receipt' if kind=='style' else 'get_creation_set_edit_receipt'
                    args={('style_id' if kind=='style' else 'set_id'):identity,'data':request}
                    pending=asyncio.create_task(mcp.call_tool(tool,args))
                    for _ in range(100):
                        if Path(str(flag)+'-'+kind).exists():break
                        await asyncio.sleep(.05)
                    else:raise AssertionError('Edit did not commit')
                    pending.cancel()
                    try:await pending
                    except asyncio.CancelledError:pass
                    found=await mcp.call_tool(get,{'request_id':request['request_id']})
                    assert not found.is_error and found.structured_content['changed'] is False
                    assert found.structured_content['result_revision_id']==source['id']
                    repeat=await mcp.call_tool(tool,args)
                    assert not repeat.is_error and repeat.structured_content==found.structured_content
                    conflict=await mcp.call_tool(tool,{**args,'data':{**request,'name':'jiné'}})
                    assert conflict.is_error
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);ui.close();agent.close()
    assert all(token not in out+err for token in (READ_STYLE,WRITE_STYLE,READ_SET,WRITE_SET))
