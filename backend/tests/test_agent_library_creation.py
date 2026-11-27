from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from test_agent_audio_api import auth
from test_creation_set_export import seed

STYLE_READ, STYLE_WRITE, SET_READ, SET_WRITE = ('A'*43, 'B'*43, 'C'*43, 'D'*43)

def fixture(tmp_path, monkeypatch):
    ui, agent, prompt, style, item = seed(tmp_path, monkeypatch)
    for key, token in [('MUSIC_STYLES', STYLE_READ), ('MUSIC_STYLES_WRITE', STYLE_WRITE),
                       ('CREATION_SETS', SET_READ), ('CREATION_SETS_WRITE', SET_WRITE)]:
        monkeypatch.setenv('NEWSRS_AGENT_'+key+'_TOKEN', token)
    return ui, agent, prompt, style, item

def test_recoverable_creation_duplication_and_backup(tmp_path, monkeypatch):
    from newsrs.backup_bundle import create_backup, restore_backup
    ui, agent, prompt, style, item = fixture(tmp_path, monkeypatch)
    style_create = {'id':str(uuid4()), 'name':'Nový styl', 'instruction':'pop'}
    set_create = {'id':str(uuid4()), 'name':'Nová sada', 'prompt_revision_id':prompt['current']['id'], 'style_revision_id':style['id']}
    style_copy = {'id':str(uuid4()), 'name':'Kopie stylu', 'expected_revision_id':style['id']}
    set_copy = {'id':str(uuid4()), 'name':'Kopie sady', 'expected_revision_id':item['id']}
    cases = [('/api/v1/music/style-creations', '/api/v1/music/style-creations/', STYLE_WRITE, STYLE_READ, style_create, None),
             (f"/api/v1/music/styles/{style['style_id']}/creation-requests", '/api/v1/music/style-creations/', STYLE_WRITE, STYLE_READ, style_copy, style['style_id']),
             ('/api/v1/creation-set-creations', '/api/v1/creation-set-creations/', SET_WRITE, SET_READ, set_create, None),
             (f"/api/v1/creation-sets/{item['set_id']}/creation-requests", '/api/v1/creation-set-creations/', SET_WRITE, SET_READ, set_copy, item['set_id'])]
    receipts=[]
    for path, lookup, write, read, request, source in cases:
        assert agent.post(path, headers=auth(read), json=request).status_code == 403
        assert agent.get(lookup+request['id'], headers=auth(write)).status_code == 403
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:agent.post(path,headers=auth(write),json=request), range(2)))
        assert [r.status_code for r in results] == [200,200]
        receipt=results[0].json(); assert results[1].json()==receipt
        assert receipt['id']==request['id'] and receipt['source_id']==source
        assert agent.get(lookup+request['id'],headers=auth(read)).json()==receipt
        assert agent.post(path,headers=auth(write),json={**request,'name':'Jiné zadání'}).status_code==409
        receipts.append(receipt)
    assert agent.post(f"/api/v1/music/styles/{style['style_id']}/creation-requests",headers=auth(STYLE_WRITE),
                      json={**style_copy,'id':style_create['id']}).status_code==409
    assert agent.post(f"/api/v1/creation-sets/{item['set_id']}/creation-requests",headers=auth(SET_WRITE),
                      json={**set_copy,'id':set_create['id']}).status_code==409
    assert ui.put('/api/v1/music/styles/'+style['style_id'],json={'name':'změna','description':'','instruction':'rock','enabled':True,'expected_revision_id':style['id']}).status_code==200
    content={k:v for k,v in item.items() if k not in ('id','set_id','sequence','created_at')}
    assert ui.put('/api/v1/creation-sets/'+item['set_id'],json={**content,'name':'změněná','expected_revision_id':item['id']}).status_code==200
    for case, receipt in zip(cases, receipts):
        path, lookup, write, read, request, _ = case
        assert agent.post(path, headers=auth(write), json=request).json()==receipt
    assert agent.post(f"/api/v1/music/styles/{style['style_id']}/creation-requests",headers=auth(STYLE_WRITE),
                      json={**style_copy,'id':str(uuid4())}).status_code==409
    assert agent.post(f"/api/v1/creation-sets/{item['set_id']}/creation-requests",headers=auth(SET_WRITE),
                      json={**set_copy,'id':str(uuid4())}).status_code==409
    archive=tmp_path/'backup.zip'; create_backup(tmp_path,archive); restore_backup(archive,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    for case, receipt in zip(cases,receipts):
        path, lookup, write, read, request, _ = case
        assert agent.get(lookup+request['id'],headers=auth(read)).json()==receipt
        assert agent.post(path,headers=auth(write),json=request).json()==receipt

def test_old_database_migrates_and_invalid_receipt_rejected(tmp_path, monkeypatch):
    import sqlite3
    import pytest
    from newsrs.backup_bundle import BackupError, create_backup, restore_backup
    ui, agent, _, _, _ = fixture(tmp_path,monkeypatch)
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0101_creation_set_imports'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0101_creation_set_imports')
    restore_backup(archive,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert db.execute('SELECT count(*) FROM agent_library_creations').fetchone()[0]==0
    request={'id':str(uuid4()),'name':'Test','instruction':'ambient'}
    assert agent.post('/api/v1/music/style-creations',headers=auth(STYLE_WRITE),json=request).status_code==200
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
        db.execute('DROP TRIGGER agent_library_creations_no_update')
        db.execute('UPDATE agent_library_creations SET revision_id=?',(str(uuid4()),))
    with pytest.raises(BackupError): create_backup(tmp_path/'restored',tmp_path/'bad.zip')

def test_real_mcp_creates_reads_and_replays(tmp_path, monkeypatch):
    import asyncio, os, socket, subprocess, sys, time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request, urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _, _, prompt, style, item = fixture(tmp_path,monkeypatch)
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    flag=tmp_path/'committed'
    script='''import os,time,sys
from pathlib import Path
from newsrs import agent_library_creation
original=agent_library_creation.create
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():
  flag.write_text('committed');time.sleep(2)
 return result
agent_library_creation.create=delayed
from newsrs import music_styles, creation_sets
def delay_revision(module, label):
 original = module.update_style_with_revision_id if label == 'style' else module.update_set_with_revision_id
 def wrapped(*args, **kwargs):
  result=original(*args, **kwargs)
  flag=Path(os.environ['NEWSRS_TEST_COMMITTED'] + '-' + label)
  if not flag.exists():
   flag.write_text('committed');time.sleep(2)
  return result
 if label == 'style': module.update_style_with_revision_id=wrapped
 else: module.update_set_with_revision_id=wrapped
delay_revision(music_styles, 'style')
delay_revision(creation_sets, 'set')
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy(); env.update(NEWSRS_DATA_DIR=str(tmp_path),PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/music/styles',headers=auth(STYLE_READ)),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Service did not start')
        mcp_env={key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
        mcp_env.update(PYTHONPATH=str(backend), NEWSRS_AGENT_AUDIO_PORT=str(port), NEWSRS_MCP_ALLOWED_SCOPES='MUSIC_STYLES,MUSIC_STYLES_WRITE,CREATION_SETS,CREATION_SETS_WRITE')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
        async def exercise():
            async with Client(params) as mcp:
                cases=[('create_music_style_recoverable',{'style':{'id':str(uuid4()),'name':'MCP styl','instruction':'jazz'}},'get_music_style_creation','style'),
                       ('duplicate_music_style_recoverable',{'style_id':style['style_id'],'duplicate':{'id':str(uuid4()),'name':'MCP kopie','expected_revision_id':style['id']}},'get_music_style_creation','style'),
                       ('create_creation_set_recoverable',{'data':{'id':str(uuid4()),'name':'MCP sada','prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id']}},'get_creation_set_creation','set'),
                       ('duplicate_creation_set_recoverable',{'set_id':item['set_id'],'data':{'id':str(uuid4()),'name':'MCP sada kopie','expected_revision_id':item['id']}},'get_creation_set_creation','set')]
                name,args,read,kind=cases[0]
                pending=asyncio.create_task(mcp.call_tool(name,args))
                for _ in range(100):
                    if flag.exists(): break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Creation did not commit')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                found=await mcp.call_tool(read,{'identifier':args['style']['id']})
                assert not found.is_error and found.structured_content['id']==args['style']['id']
                for name, args, read, kind in cases:
                    first=await mcp.call_tool(name,args); assert not first.is_error, first
                    receipt=first.structured_content; assert receipt['kind']==kind
                    second=await mcp.call_tool(name,args); assert not second.is_error and second.structured_content==receipt
                    found=await mcp.call_tool(read,{'identifier':receipt['id']}); assert not found.is_error and found.structured_content==receipt
                style_revision = str(uuid4())
                set_revision = str(uuid4())
                style_update = {'style_id':style['style_id'], 'style':{'name':'Po přerušení', 'description':'',
                    'instruction':'ambient', 'enabled':True, 'expected_revision_id':style['id'], 'request_revision_id':style_revision}}
                content = {key:value for key,value in item.items() if key not in ('id','set_id','sequence','created_at')}
                set_update = {'set_id':item['set_id'], 'data':{**content, 'name':'Sada po přerušení',
                    'expected_revision_id':item['id'], 'request_revision_id':set_revision}}
                for label, name, args, read, revision in (
                    ('set','update_creation_set',set_update,'get_creation_set_revision',set_revision),
                    ('style','update_music_style',style_update,'get_music_style_revision',style_revision)):
                    pending=asyncio.create_task(mcp.call_tool(name,args))
                    for _ in range(100):
                        if Path(str(flag)+'-'+label).exists(): break
                        await asyncio.sleep(.05)
                    else: raise AssertionError(label+' update did not commit')
                    pending.cancel()
                    try: await pending
                    except asyncio.CancelledError: pass
                    found=await mcp.call_tool(read,{'revision_id':revision})
                    assert not found.is_error and found.structured_content['id']==revision
                    replay=await mcp.call_tool(name,args)
                    assert not replay.is_error and replay.structured_content['id']==revision
                    key='style' if label=='style' else 'data'
                    conflict=await mcp.call_tool(name,{**args,key:{**args[key], 'name':'Jiné zadání'}})
                    assert conflict.is_error
        asyncio.run(exercise())
    finally:
        process.terminate(); out,err=process.communicate(timeout=10)
    assert all(token not in out+err for token in (STYLE_READ,STYLE_WRITE,SET_READ,SET_WRITE))
