import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import sqlite3
from uuid import uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy.orm import Session
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from newsrs.models import PromptTemplate,PromptRevision
from test_agent_audio_api import client,auth
from test_job_queue import fixture_queue

READ='p'*43
WRITE='P'*43

def setup(tmp_path,monkeypatch):
    db,engine,_,_,ordinary,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPT_TRANSFER_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPT_TRANSFER_WRITE_TOKEN',WRITE)
    return db,engine,ordinary,client()

def bundle():return {'format':'newsrs-prompts','version':1,'prompts':[{'name':'Zprávy','enabled':True,'revisions':[{'instruction':'První'},{'instruction':'Druhá'}]}]}

def test_preview_import_scope_replay_and_backup(tmp_path,monkeypatch):
    _,engine,ordinary,agent=setup(tmp_path,monkeypatch)
    try:
        payload={'request_id':str(uuid4()),'bundle':bundle()};root='/api/v1/prompt-transfer'
        assert agent.post(root+'/preview',json={'bundle':bundle()}).status_code==401
        assert agent.post(root+'/preview',headers=auth(WRITE),json={'bundle':bundle()}).status_code==403
        assert agent.post(root+'/import',headers=auth(READ),json=payload).status_code==403
        before=ordinary.get('/api/v1/prompts').json()
        preview=agent.post(root+'/preview',headers=auth(READ),json={'bundle':bundle()}).json()
        assert preview['count']==1 and preview['total_revisions']==2 and preview['prompts'][0]['current_instruction']=='Druhá'
        assert ordinary.get('/api/v1/prompts').json()==before
        with ThreadPoolExecutor(max_workers=2) as pool:replies=list(pool.map(lambda _:agent.post(root+'/import',headers=auth(WRITE),json=payload),range(2)))
        assert all(r.status_code==200 for r in replies) and replies[0].json()==replies[1].json()
        receipt=replies[0].json();assert receipt['bundle_sha256']==preview['bundle_sha256'] and receipt['revision_counts']==[2]
        prompt_id=receipt['prompt_ids'][0];history=ordinary.get('/api/v1/prompts/'+prompt_id+'/revisions').json()
        assert [x['instruction'] for x in history]==['Druhá','První'] and {x['origin'] for x in history}=={'imported'}
        assert agent.get(root+'/imports/'+payload['request_id'],headers=auth(READ)).json()==receipt
        altered=bundle();altered['prompts'][0]['revisions'][0]['instruction']='jiný'
        assert agent.post(root+'/import',headers=auth(WRITE),json={**payload,'bundle':altered}).status_code==409
        raw=b'{"bundle":{"format":"newsrs-prompts","version":1,"version":1,"prompts":[]}}'
        assert agent.post(root+'/preview',headers=auth(READ),content=raw).status_code==422
        assert agent.post(root+'/preview',headers=auth(READ),content=b'x'*(512*1024+8193)).status_code==413
        invalid=bundle();invalid['version']=True
        assert agent.post(root+'/import',headers=auth(WRITE),json={'request_id':str(uuid4()),'bundle':invalid}).status_code==422
        archive=tmp_path/'import.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.post(root+'/import',headers=auth(WRITE),json=payload).json()==receipt
        assert agent.get(root+'/imports/'+payload['request_id'],headers=auth(READ)).json()==receipt
    finally:engine.dispose()

def test_export_chunk_snapshot_and_large_split(tmp_path,monkeypatch):
    _,engine,ordinary,agent=setup(tmp_path,monkeypatch)
    try:
        # Incompressible-ish revision text forces more than one ZIP chunk.
        with Session(engine) as session:
            for i in range(205):
                t=PromptTemplate(name=f'Test {i:03}',enabled=True);session.add(t);session.flush()
                session.add(PromptRevision(template_id=t.id,sequence=1,instruction=os.urandom(1200).hex(),origin='local'))
            session.commit()
        url='/api/v1/prompt-transfer/export';first=agent.get(url,params={'format':'zip'},headers=auth(READ)).json()
        assert first['next_offset'] is not None
        chunk=base64.b64decode(first['base64']);cursor=first['next_offset'];digest=first['sha256']
        assert agent.get(url,params={'format':'zip','offset':cursor},headers=auth(READ)).status_code==422
        while cursor is not None:
            reply=agent.get(url,params={'format':'zip','offset':cursor,'sha256':digest},headers=auth(READ))
            assert reply.status_code==200
            part=reply.json();chunk+=base64.b64decode(part['base64']);cursor=part['next_offset']
        assert sha256(chunk).hexdigest()==digest
        with ZipFile(BytesIO(chunk)) as z:
            assert len(z.namelist())>=2
            for name in z.namelist():assert ordinary.post('/api/v1/prompts/import-preview',content=z.read(name)).status_code==200
        ordinary.post('/api/v1/prompts',json={'name':'Změněno','instruction':'Nové'})
        assert agent.get(url,params={'format':'zip','offset':first['next_offset'],'sha256':digest},headers=auth(READ)).status_code==409
        assert agent.get(url,params={'format':'json'},headers=auth(READ)).status_code==409
    finally:engine.dispose()

def test_atomic_failure_corrupt_receipt_and_old_restore(tmp_path,monkeypatch):
    db,engine,ordinary,agent=setup(tmp_path,monkeypatch)
    try:
        data={'request_id':str(uuid4()),'bundle':bundle()};url='/api/v1/prompt-transfer/import';before=ordinary.get('/api/v1/prompts').json()
        with sqlite3.connect(db) as c:c.execute("CREATE TRIGGER fail_import BEFORE INSERT ON agent_prompt_imports BEGIN SELECT RAISE(ABORT,'failure'); END")
        from fastapi.testclient import TestClient
        failure=TestClient(agent.app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
        assert failure.post(url,headers=auth(WRITE),json=data).status_code==500
        assert ordinary.get('/api/v1/prompts').json()==before
        with sqlite3.connect(db) as c:c.execute('DROP TRIGGER fail_import')
        assert agent.post(url,headers=auth(WRITE),json=data).status_code==200
        with sqlite3.connect(db) as c:c.execute("UPDATE agent_prompt_imports SET revision_counts_json='[1]' WHERE id=?",(data['request_id'],))
        with pytest.raises(BackupError,match='importu promptů'):create_backup(tmp_path,tmp_path/'bad.zip')
    finally:engine.dispose()

def test_restore_older_0067(tmp_path,monkeypatch):
    db,engine,_,_=setup(tmp_path,monkeypatch);engine.dispose()
    with sqlite3.connect(db) as c:
        c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy');c.execute('DROP TABLE agent_local_start_requests')
        c.execute('DROP TABLE idle_player_presence')
        c.execute('DROP TABLE idle_player_epoch')
        c.execute('DROP TABLE agent_local_control_requests')
        c.execute('DROP TABLE agent_local_control_policy')
        c.execute('DROP TABLE local_player_report')
        c.execute('DROP TABLE agent_feed_conflict_requests')
        c.execute('DROP TABLE agent_feed_conflict_policy')
        c.execute('DROP TABLE agent_opml_requests')
        c.execute('DROP TABLE agent_opml_policy')
        c.execute('DROP TABLE agent_feed_delete_requests')
        c.execute('DROP TABLE agent_feed_delete_policy')
        c.execute('DROP TABLE agent_feed_refresh_requests')
        c.execute('DROP TABLE agent_feed_refresh_policy')
        c.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_memory_percent')
        c.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_percent')
        c.execute('DROP TABLE agent_prompt_imports');c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0067_agent_feed_rules'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0067_agent_feed_rules');restore_backup(archive,tmp_path/'restored')
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as c:assert c.execute('SELECT count(*) FROM agent_prompt_imports').fetchone()[0]==0

def test_real_stdio_mcp_recover_import_and_export(tmp_path,monkeypatch):
    import asyncio,socket,subprocess,sys,time
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,ordinary,_=setup(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_prompt_transfer
original=agent_prompt_transfer.import_prompts
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_prompt_transfer.import_prompts=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/prompt-transfer/export',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_PROMPT_TRANSFER_READ_TOKEN':READ,
            'NEWSRS_AGENT_PROMPT_TRANSFER_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'PROMPT_TRANSFER_READ,PROMPT_TRANSFER_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                tools={item.name for item in (await mcp.list_tools()).tools}
                assert {'preview_prompt_import','import_prompts','get_prompt_import','export_prompts'}<=tools and 'create_prompt' not in tools
                data={'request_id':str(uuid4()),'bundle':bundle()}
                preview=await mcp.call_tool('preview_prompt_import',{'request':{'bundle':data['bundle']}})
                assert not preview.is_error and preview.structured_content['count']==1
                pending=asyncio.create_task(mcp.call_tool('import_prompts',{'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Import did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_prompt_import',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['bundle_sha256']==preview.structured_content['bundle_sha256']
                again=await mcp.call_tool('import_prompts',{'request':data})
                assert not again.is_error and again.structured_content==result.structured_content
                exported=await mcp.call_tool('export_prompts',{'format':'json'})
                assert not exported.is_error and sha256(base64.b64decode(exported.structured_content['base64'])).hexdigest()==exported.structured_content['sha256']
                zipped=await mcp.call_tool('export_prompts',{'format':'zip'})
                assert not zipped.is_error and zipped.structured_content['format']=='zip'
                assert (await mcp.call_tool('export_prompts',{'format':'zip','offset':1})).is_error
                assert len(result.structured_content['prompt_ids'])==1
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and WRITE not in out+err

def test_export_chunk_validation_rejects_nonprogress_and_truncated_data():
    from pydantic import ValidationError
    from newsrs.agent_prompt_transfer import ExportChunk
    with pytest.raises(ValidationError):
        ExportChunk(format='zip',offset=0,total_bytes=1,sha256='0'*64,base64='',next_offset=0)
    with pytest.raises(ValidationError):
        ExportChunk(format='zip',offset=0,total_bytes=3,sha256='0'*64,base64=base64.b64encode(b'ab').decode(),next_offset=2)
