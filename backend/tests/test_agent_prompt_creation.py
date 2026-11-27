from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='r'*43
WRITE='w'*43

def setup(tmp_path,monkeypatch):
    _,engine,_,_,ordinary,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_WRITE_TOKEN',WRITE)
    return engine,ordinary,client()

def test_creation_replay_changes_concurrency_and_backup(tmp_path,monkeypatch):
    engine,ordinary,api=setup(tmp_path,monkeypatch)
    identifier=str(uuid4());path='/api/v1/prompt-creations/'+identifier;request={'name':'Původní','instruction':'Původní pokyn'}
    try:
        assert api.post(path,headers=auth(READ),json=request).status_code==403
        assert api.get(path,headers=auth(WRITE)).status_code==403
        assert api.get(path,headers=auth(READ)).status_code==404
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda _:api.post(path,headers=auth(WRITE),json=request),range(2)))
        assert [r.status_code for r in responses]==[200,200]
        receipt=responses[0].json();assert responses[1].json()==receipt and receipt['prompt_id']==identifier
        assert api.post(path,headers=auth(WRITE),json={**request,'name':'Jiné'}).status_code==409
        response=api.get(path,headers=auth(READ));assert response.json()==receipt and response.headers['cache-control']=='private, no-store'
        assert ordinary.patch('/api/v1/prompts/'+identifier,json={'name':'Pozdější'}).status_code==200
        assert ordinary.post('/api/v1/prompts/'+identifier+'/revisions',json={'expected_revision_id':receipt['revision_id'],'instruction':'Nový pokyn'}).status_code==200
        assert api.post(path,headers=auth(WRITE),json=request).json()==receipt
        legacy=str(uuid4());assert api.post('/api/v1/prompts/'+legacy,headers=auth(WRITE),json=request).status_code==201
        assert api.post('/api/v1/prompt-creations/'+legacy,headers=auth(WRITE),json=request).status_code==409
        archive=tmp_path/'prompt-backup.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert api.get(path,headers=auth(READ)).json()==receipt
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
            db.execute('DROP TRIGGER agent_prompt_creations_no_update')
            db.execute('UPDATE agent_prompt_creations SET revision_id=? WHERE prompt_id=?',(str(uuid4()),identifier))
        with pytest.raises(BackupError):create_backup(tmp_path/'restored',tmp_path/'invalid.zip')
    finally:engine.dispose()

def test_previous_schema_restore(tmp_path,monkeypatch):
    engine,_,_=setup(tmp_path,monkeypatch)
    try:
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations')
            db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0105_agent_stream_edits'")
        archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0105_agent_stream_edits');restore_backup(archive,tmp_path/'old-restored')
        with sqlite3.connect(tmp_path/'old-restored'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
            assert db.execute('SELECT count(*) FROM agent_prompt_creations').fetchone()==(0,)
    finally:engine.dispose()

def test_real_mcp_recovers_lost_creation_response(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    engine,_,_=setup(tmp_path,monkeypatch);backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    flag=tmp_path/'committed'
    script='''import os,sys,time
from pathlib import Path
from newsrs import agent_prompt_creation
original=agent_prompt_creation.create
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():flag.write_text('committed');time.sleep(2)
 return result
agent_prompt_creation.create=delayed
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/prompts',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        mcp_env={key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
        mcp_env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_AUDIO_PORT=str(port),NEWSRS_MCP_ALLOWED_SCOPES='PROMPTS,PROMPTS_WRITE')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
        async def exercise():
            args={'prompt_id':str(uuid4()),'prompt':{'name':'MCP','instruction':'Původní pokyn'}}
            async with Client(params) as mcp:
                pending=asyncio.create_task(mcp.call_tool('create_prompt_recoverable',args))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Creation not committed')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                found=await mcp.call_tool('get_prompt_creation',{'prompt_id':args['prompt_id']})
                assert not found.is_error and found.structured_content['name']=='MCP'
                replay=await mcp.call_tool('create_prompt_recoverable',args)
                assert not replay.is_error and replay.structured_content==found.structured_content
                assert (await mcp.call_tool('create_prompt_recoverable',{**args,'prompt':{**args['prompt'],'name':'Jiný'}})).is_error
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and WRITE not in out+err
