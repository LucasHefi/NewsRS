from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from newsrs.migrate import upgrade_database
from newsrs.main import app
from test_agent_audio_api import client,auth

READ='r'*43
PREVIEW='s'*43

def test_import_preview_validates_archive_without_mutation(tmp_path,monkeypatch):
    from copy import deepcopy
    ui,_,_,_,item=seed(tmp_path,monkeypatch)
    archive=ui.get(f"/api/v1/creation-sets/{item['set_id']}/revisions/{item['id']}/export").json()
    before={path:ui.get(path).json() for path in ('/api/v1/creation-sets','/api/v1/prompts','/api/v1/music/styles')}
    response=ui.post('/api/v1/creation-sets/import-preview',json={'archive':archive})
    assert response.status_code==200 and 'no-store' in response.headers['cache-control']
    assert response.json()==archive
    invalid=[]
    for section,key,value in [('set','style_revision_id',str(uuid4())),('prompt','instruction','  změněno  '),
                              ('style','instruction','\u0000'),('set','duration_seconds',True),
                              ('style','sequence',0),('prompt','revision_id','bad')]:
        candidate=deepcopy(archive);candidate[section][key]=value;invalid.append(candidate)
    extra=deepcopy(archive);extra['set']['unexpected']='value';invalid.append(extra)
    for candidate in invalid:
        assert ui.post('/api/v1/creation-sets/import-preview',json={'archive':candidate}).status_code==422
    assert {path:ui.get(path).json() for path in before}==before

def test_import_is_atomic_recoverable_and_survives_backup(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from copy import deepcopy
    from newsrs.backup_bundle import create_backup,restore_backup
    ui,_,_,_,item=seed(tmp_path,monkeypatch)
    archive=ui.get(f"/api/v1/creation-sets/{item['set_id']}/revisions/{item['id']}/export").json()
    request={'request_id':str(uuid4()),'archive':archive}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:ui.post('/api/v1/creation-sets/import',json=request),range(2)))
    assert [r.status_code for r in results]==[200,200]
    receipt=results[0].json();assert results[1].json()==receipt
    assert receipt['set_revision_id']!=item['id'] and receipt['archive']==archive
    assert ui.get('/api/v1/creation-sets/imports/'+request['request_id']).json()==receipt
    origin=ui.get('/api/v1/creation-sets/revisions/'+receipt['set_revision_id']+'/import-origin').json()
    assert origin['id']==receipt['id'] and origin['queried_revision_id']==receipt['set_revision_id']
    imported=ui.get('/api/v1/creation-sets/revisions/'+receipt['set_revision_id']).json()
    assert origin['local_set_id']==imported['set_id']
    assert imported['prompt_revision_id']==receipt['prompt_revision_id']
    assert imported['style_revision_id']==receipt['style_revision_id'] and imported['duration_seconds']==90
    assert ui.post(f"/api/v1/creation-sets/{imported['set_id']}/prepare",json={'expected_revision_id':imported['id']}).status_code==200
    content={k:v for k,v in imported.items() if k not in ('id','set_id','sequence','created_at')}
    edited=ui.put('/api/v1/creation-sets/'+imported['set_id'],json={**content,'description':'změněno','expected_revision_id':imported['id']}).json()
    later=ui.get('/api/v1/creation-sets/revisions/'+edited['id']+'/import-origin').json()
    assert later['id']==receipt['id'] and later['queried_revision_id']==edited['id'] and later['local_set_id']==imported['set_id']
    assert later['archive']['set']['description']!=edited['description']
    assert ui.get('/api/v1/creation-sets/revisions/'+item['id']+'/import-origin').status_code==404
    modified=deepcopy(request);modified['archive']['set']['name']='Jiná sada'
    assert ui.post('/api/v1/creation-sets/import',json=modified).status_code==409
    assert len(ui.get('/api/v1/creation-sets').json())==2
    backup=tmp_path/'import.zip';create_backup(tmp_path,backup);restore_backup(backup,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    assert ui.get('/api/v1/creation-sets/imports/'+request['request_id']).json()==receipt
    assert ui.post('/api/v1/creation-sets/import',json=request).json()==receipt

def test_import_rejects_ambiguous_or_oversized_json(tmp_path,monkeypatch):
    ui,_,_,_,_=seed(tmp_path,monkeypatch)
    for path in ('/api/v1/creation-sets/import-preview','/api/v1/creation-sets/import'):
        assert ui.post(path,content='{"archive":{},"archive":{}}',headers={'content-type':'application/json'}).status_code==422
        assert ui.post(path,content=' '+(' '*262144),headers={'content-type':'application/json'}).status_code==413

def test_0100_backup_restores_with_empty_import_history(tmp_path,monkeypatch):
    import sqlite3
    from newsrs.backup_bundle import create_backup,restore_backup
    ui,_,_,_,_=seed(tmp_path,monkeypatch)
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0100_vst3_live_check'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0100_vst3_live_check')
    restore_backup(archive,tmp_path/'restored')
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert db.execute('SELECT count(*) FROM creation_set_imports').fetchone()[0]==0

def test_corrupt_import_receipt_rejected_by_backup(tmp_path,monkeypatch):
    import sqlite3
    from newsrs.backup_bundle import BackupError,create_backup
    ui,_,_,_,item=seed(tmp_path,monkeypatch)
    archive=ui.get(f"/api/v1/creation-sets/{item['set_id']}/revisions/{item['id']}/export").json()
    assert ui.post('/api/v1/creation-sets/import',json={'request_id':str(uuid4()),'archive':archive}).status_code==200
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TRIGGER creation_set_imports_no_update')
        db.execute("UPDATE creation_set_imports SET archive_sha256=?",('0'*64,))
    with pytest.raises(BackupError):create_backup(tmp_path,tmp_path/'bad.zip')

def test_agent_import_scopes_and_replay(tmp_path,monkeypatch):
    ui,agent,_,_,item=seed(tmp_path,monkeypatch)
    read='L'*43;write='W'*43
    monkeypatch.setenv('NEWSRS_AGENT_CREATION_SET_TRANSFER_READ_TOKEN',read)
    monkeypatch.setenv('NEWSRS_AGENT_CREATION_SET_TRANSFER_WRITE_TOKEN',write)
    archive=ui.get(f"/api/v1/creation-sets/{item['set_id']}/revisions/{item['id']}/export").json()
    payload={'request_id':str(uuid4()),'archive':archive};root='/api/v1/creation-set-transfer'
    assert agent.post(root+'/preview',json={'archive':archive}).status_code==401
    assert agent.post(root+'/preview',headers=auth(write),json={'archive':archive}).status_code==403
    assert agent.post(root+'/import',headers=auth(read),json=payload).status_code==403
    assert agent.post(root+'/preview',headers=auth(read),json={'archive':archive}).json()==archive
    first=agent.post(root+'/import',headers=auth(write),json=payload)
    assert first.status_code==200
    assert agent.post(root+'/import',headers=auth(write),json=payload).json()==first.json()
    assert agent.get(root+'/imports/'+payload['request_id'],headers=auth(read)).json()==first.json()
    assert agent.get(root+'/revisions/'+first.json()['set_revision_id']+'/origin',headers=auth(read)).json()['id']==first.json()['id']
    assert agent.get(root+'/imports/'+payload['request_id'],headers={**auth(read),'Origin':'http://localhost'}).status_code==403

def test_real_mcp_set_import_recovers_interrupted_response(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    ui,_,_,_,item=seed(tmp_path,monkeypatch)
    archive=ui.get(f"/api/v1/creation-sets/{item['set_id']}/revisions/{item['id']}/export").json()
    read='L'*43;write='W'*43;flag=tmp_path/'committed'
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    script='''import os,time
from pathlib import Path
from newsrs import creation_set_import
original=creation_set_import.import_archive
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('committed')
 time.sleep(2)
 return result
creation_set_import.import_archive=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_CREATION_SET_TRANSFER_READ_TOKEN=read,
        NEWSRS_AGENT_CREATION_SET_TRANSFER_WRITE_TOKEN=write,NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/creation-set-transfer/imports/{uuid4()}',headers=auth(read)),timeout=1):pass
            except URLError as exc:
                if getattr(exc,'code',None)==404:break
                time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_CREATION_SET_TRANSFER_READ_TOKEN':read,
            'NEWSRS_AGENT_CREATION_SET_TRANSFER_WRITE_TOKEN':write,'NEWSRS_MCP_ALLOWED_SCOPES':'CREATION_SET_TRANSFER_READ,CREATION_SET_TRANSFER_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                names={tool.name for tool in (await mcp.list_tools()).tools}
                assert names=={'preview_creation_set_import','import_creation_set','get_creation_set_import','get_creation_set_import_origin'}
                preview=await mcp.call_tool('preview_creation_set_import',{'request':{'archive':archive}})
                assert not preview.is_error and preview.structured_content==archive
                rid=str(uuid4());args={'request':{'request_id':rid,'archive':archive}}
                pending=asyncio.create_task(mcp.call_tool('import_creation_set',args))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Import did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_creation_set_import',{'request_id':rid})
                assert not result.is_error and result.structured_content['archive']==archive
                origin=await mcp.call_tool('get_creation_set_import_origin',{'revision_id':result.structured_content['set_revision_id']})
                assert not origin.is_error and origin.structured_content['id']==result.structured_content['id']
                assert origin.structured_content['queried_revision_id']==result.structured_content['set_revision_id']
                imported=ui.get('/api/v1/creation-sets/revisions/'+result.structured_content['set_revision_id']).json()
                content={k:v for k,v in imported.items() if k not in ('id','set_id','sequence','created_at')}
                edited=ui.put('/api/v1/creation-sets/'+imported['set_id'],json={**content,'description':'nová verze','expected_revision_id':imported['id']}).json()
                later=await mcp.call_tool('get_creation_set_import_origin',{'revision_id':edited['id']})
                assert not later.is_error and later.structured_content['id']==rid and later.structured_content['queried_revision_id']==edited['id']
                assert later.structured_content['local_set_id']==imported['set_id'] and later.structured_content['archive']['set']['description']!=edited['description']
                repeated=await mcp.call_tool('import_creation_set',args)
                assert not repeated.is_error and repeated.structured_content==result.structured_content
        asyncio.run(exercise())
        assert len(ui.get('/api/v1/creation-sets').json())==2
    finally:
        process.terminate();out,err=process.communicate(timeout=10)
    assert all(token not in out+err for token in (read,write))

def seed(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    monkeypatch.setenv('NEWSRS_AGENT_CREATION_SETS_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_CREATION_SETS_PREVIEW_TOKEN',PREVIEW)
    ui=TestClient(app);prompt=ui.post('/api/v1/prompts',json={'name':'Původní název','instruction':'Původní text'}).json()
    style=ui.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'Původní styl','instruction':'ambient'}).json()
    item=ui.post('/api/v1/creation-sets',json={'id':str(uuid4()),'name':'Archivní sada','prompt_revision_id':prompt['current']['id'],
        'style_revision_id':style['id'],'duration_seconds':90}).json()
    return ui,client(),prompt,style,item

def test_historical_export_retains_inputs_even_after_edits(tmp_path,monkeypatch):
    ui,agent,prompt,style,item=seed(tmp_path,monkeypatch)
    url=f"/api/v1/creation-sets/{item['set_id']}/revisions/{item['id']}/export"
    assert ui.post('/api/v1/prompts/'+prompt['id']+'/revisions',json={'expected_revision_id':prompt['current']['id'],'instruction':'Nový text'}).status_code==200
    assert ui.patch('/api/v1/prompts/'+prompt['id'],json={'name':'Aktuální název','enabled':False}).status_code==200
    assert ui.put('/api/v1/music/styles/'+style['style_id'],json={'expected_revision_id':style['id'],'name':'Nový styl','description':'','instruction':'rock','enabled':False}).status_code==200
    response=ui.get(url);assert response.status_code==200 and 'no-store' in response.headers['cache-control']
    value=response.json();assert value['format']=='newsrs-creation-set-revision' and value['version']==1
    assert value['set']['id']==item['id'] and value['set']['duration_seconds']==90
    assert value['prompt']['revision_id']==prompt['current']['id'] and value['prompt']['instruction']=='Původní text'
    assert value['prompt']['current_name']=='Aktuální název' and value['prompt']['current_enabled'] is False
    assert value['style']['id']==style['id'] and value['style']['instruction']=='ambient' and value['style']['name']=='Původní styl'
    assert agent.get(url,headers=auth(READ)).status_code==403
    exported=agent.get(url,headers=auth(PREVIEW));assert exported.status_code==200
    for key in ('set','prompt','style'):assert exported.json()[key]==value[key]
    assert agent.get(url).status_code==401
    assert agent.get(url,headers={**auth(PREVIEW),'Origin':'http://127.0.0.1'}).status_code==403
    assert ui.get(f"/api/v1/creation-sets/{uuid4()}/revisions/{item['id']}/export").status_code==404
    assert ui.get(f"/api/v1/creation-sets/{item['set_id']}/revisions/{uuid4()}/export").status_code==404
    assert ui.get('/api/v1/creation-sets/bad/revisions/bad/export').status_code==422
    from newsrs.backup_bundle import create_backup, restore_backup
    archive=tmp_path/'export-test.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    restored=ui.get(url);assert restored.status_code==200
    for key in ('set','prompt','style'):assert restored.json()[key]==value[key]


def test_real_mcp_archival_export_requires_preview_scope(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,_,prompt,style,item=seed(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env.update(PYTHONPATH=str(backend))
    process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        endpoint=f"http://127.0.0.1:{port}/api/v1/creation-sets/{item['set_id']}/revisions/{item['id']}/export"
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(endpoint,headers=auth(PREVIEW)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_CREATION_SETS_PREVIEW_TOKEN':PREVIEW,
            'NEWSRS_MCP_ALLOWED_SCOPES':'CREATION_SETS_PREVIEW'})
        async def exercise():
            async with Client(params) as mcp:
                names={item.name for item in (await mcp.list_tools()).tools}
                assert 'export_creation_set_revision' in names and 'list_creation_sets' not in names
                result=await mcp.call_tool('export_creation_set_revision',{'set_id':item['set_id'],'revision_id':item['id']})
                assert not result.is_error and result.structured_content['prompt']['instruction']=='Původní text'
                assert result.structured_content['style']['id']==style['id'] and result.structured_content['set']['id']==item['id']
                assert (await mcp.call_tool('export_creation_set_revision',{'set_id':str(uuid4()),'revision_id':item['id']})).is_error
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10)
    assert PREVIEW not in out+err and READ not in out+err
