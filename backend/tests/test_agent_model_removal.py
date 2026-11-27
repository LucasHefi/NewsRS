import asyncio
from dataclasses import replace
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from sqlalchemy.orm import Session

from newsrs import agent_model_removal as control
from newsrs import agent_model_removal_api as dispatch
from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.model_catalog import MODEL_IDS
from test_agent_audio_api import auth
from test_agent_model_removal_context import MODEL, model_path, setup

READ = 'R' * 43
WRITE = 'W' * 43


def test_model_removal_journal_checks_identity_jobs_and_backup(tmp_path,monkeypatch):
    engine,queue,spec,local,agent = setup(tmp_path,monkeypatch)
    model = model_path(tmp_path); model.write_bytes(b'synthetic'); model.chmod(0o600)
    try:
        observed = agent.get('/api/v1/models/managed-removal-context/'+MODEL,headers=auth(READ)).json()
        proposal = control.Proposal(request_id=str(uuid4()),model=MODEL,expected_identity=observed['identity'],expected_size_bytes=observed['size_bytes'])
        with Session(engine) as session: assert control.submit(proposal,session).status == 'pending'
        detail=local.get('/api/v1/agent-model-removal/requests/'+proposal.request_id)
        assert detail.status_code==200 and detail.json()['status']=='pending' and detail.headers['cache-control']=='private, no-store'
        assert local.get('/api/v1/agent-model-removal/requests/'+str(uuid4())).status_code==404
        assert local.get('/api/v1/agent-model-removal/requests/not-a-uuid').status_code==422
        with Session(engine) as session: assert control.submit(proposal,session).status == 'pending'
        with Session(engine) as session,pytest.raises(HTTPException): control.submit(proposal.model_copy(update={'expected_size_bytes':1}),session)
        queue.enqueue('queued-model',replace(spec,engine='yue2',model=MODEL))
        with Session(engine) as session,pytest.raises(HTTPException): control.accept(proposal.request_id,session)
        archive=tmp_path/'pending.zip';create_backup(tmp_path,archive)
        restored=tmp_path/'restored';restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert db.execute('SELECT status FROM agent_model_removal_requests WHERE id=?',(proposal.request_id,)).fetchone()==('expired',)
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute("UPDATE agent_model_removal_requests SET dataset_tag='invalid' WHERE id=?",(proposal.request_id,))
        with pytest.raises(BackupError): create_backup(tmp_path,tmp_path/'bad.zip')
        assert model.read_bytes()==b'synthetic'
    finally:
        local.close();agent.close();engine.dispose()


def test_lost_result_is_uncertain_and_never_repeated(tmp_path,monkeypatch):
    engine,_,_,local,agent = setup(tmp_path,monkeypatch)
    local.close(); local = TestClient(local.app,client=('127.0.0.1',1234))
    model = model_path(tmp_path); model.write_bytes(b'synthetic'); model.chmod(0o600)
    observed = agent.get('/api/v1/models/managed-removal-context/'+MODEL,headers=auth(READ)).json()
    proposal = control.Proposal(request_id=str(uuid4()),model=MODEL,expected_identity=observed['identity'],expected_size_bytes=observed['size_bytes'])
    calls = []
    def lost_after_delete(*args,**kwargs):
        calls.append('remove');model.unlink();raise OSError('synthetic lost result')
    monkeypatch.setattr(dispatch,'_remove_model',lost_after_delete)
    try:
        with Session(engine) as session: control.submit(proposal,session)
        with Session(engine) as session: control.accept(proposal.request_id,session)
        with Session(engine) as session: assert control.claim(proposal.request_id,session)[1]
        url=f'/api/v1/agent-model-removal/requests/{proposal.request_id}/dispatch'
        assert local.post(url).json()['status']=='uncertain'
        assert local.get('/api/v1/agent-model-removal/requests/'+proposal.request_id).json()['status']=='uncertain'
        assert local.post(url).json()['status']=='uncertain'
        assert calls==['remove'] and not model.exists()
        with Session(engine) as session: assert control.claim(proposal.request_id,session)[1] is False
    finally:
        local.close();agent.close();engine.dispose()


def test_changed_model_and_new_job_block_previously_approved_request(tmp_path,monkeypatch):
    engine,queue,spec,local,agent = setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODEL_REMOVAL_WRITE_TOKEN',WRITE)
    model = model_path(tmp_path);model.write_bytes(b'original');model.chmod(0o600)
    try:
        observed = agent.get('/api/v1/models/managed-removal-context/'+MODEL,headers=auth(READ)).json()
        data = {'request_id':str(uuid4()),'model':MODEL,'expected_identity':observed['identity'],'expected_size_bytes':observed['size_bytes']}
        assert agent.post('/api/v1/model-removal/requests',headers=auth(READ),json=data).status_code == 403
        assert agent.get('/api/v1/model-removal/policy',headers=auth(WRITE)).status_code == 403
        assert agent.post('/api/v1/model-removal/requests',headers=auth(WRITE),json=data).json()['status'] == 'pending'
        with Session(engine) as session: assert control.accept(data['request_id'],session).status=='approved'
        model.write_bytes(b'changed');model.chmod(0o600)
        with Session(engine) as session,pytest.raises(HTTPException): control.claim(data['request_id'],session)
        current = agent.get('/api/v1/models/managed-removal-context/'+MODEL,headers=auth(READ)).json()
        next_request=control.Proposal(request_id=str(uuid4()),model=MODEL,expected_identity=current['identity'],expected_size_bytes=current['size_bytes'])
        with Session(engine) as session: control.submit(next_request,session)
        with Session(engine) as session: control.accept(next_request.request_id,session)
        queue.enqueue('new-job-after-approval',replace(spec,engine='yue2',model=MODEL))
        with Session(engine) as session,pytest.raises(HTTPException): control.claim(next_request.request_id,session)
        assert model.read_bytes()==b'changed'
    finally:
        local.close();agent.close();engine.dispose()


def test_policy_change_after_claim_prevents_removal(tmp_path,monkeypatch):
    engine,_,_,local,agent = setup(tmp_path,monkeypatch)
    local.close();local=TestClient(local.app,client=('127.0.0.1',1234))
    model=model_path(tmp_path);model.write_bytes(b'synthetic');model.chmod(0o600)
    observed=agent.get('/api/v1/models/managed-removal-context/'+MODEL,headers=auth(READ)).json()
    proposal=control.Proposal(request_id=str(uuid4()),model=MODEL,expected_identity=observed['identity'],expected_size_bytes=observed['size_bytes'])
    try:
        with Session(engine) as session:control.submit(proposal,session)
        with Session(engine) as session:control.accept(proposal.request_id,session)
        with Session(engine) as session:assert control.claim(proposal.request_id,session)[1]
        with Session(engine) as session:control.set_policy('direct',0,session)
        with Session(engine) as session:
            receipt,dataset=control.take(proposal.request_id,session)
            assert receipt.status=='uncertain' and dataset is None
        assert model.read_bytes()==b'synthetic'
        with Session(engine) as session:control.set_policy('review',1,session)
        next_request=proposal.model_copy(update={'request_id':str(uuid4())})
        with Session(engine) as session:control.submit(next_request,session)
        with Session(engine) as session:control.accept(next_request.request_id,session)
        with Session(engine) as session:assert control.claim(next_request.request_id,session)[1]
        original=dispatch._remove_model
        def change_policy_first(*args,**kwargs):
            with Session(engine) as session:control.set_policy('direct',2,session)
            return original(*args,**kwargs)
        monkeypatch.setattr(dispatch,'_remove_model',change_policy_first)
        result=local.post(f'/api/v1/agent-model-removal/requests/{next_request.request_id}/dispatch')
        assert result.status_code==200 and result.json()['status']=='uncertain'
        assert model.read_bytes()==b'synthetic'
    finally:
        local.close();agent.close();engine.dispose()


def test_previous_schema_restore_creates_empty_model_removal_journal(tmp_path,monkeypatch):
    engine,_,_,local,agent = setup(tmp_path,monkeypatch)
    local.close();agent.close();engine.dispose()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0092_agent_visual_control'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0092_agent_visual_control')
    restored=tmp_path/'restored-old';restore_backup(archive,restored)
    with sqlite3.connect(restored/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
        assert db.execute('SELECT count(*) FROM agent_model_removal_requests').fetchone()==(0,)


def test_restore_never_replays_pending_or_executing_removals(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    model=model_path(tmp_path);model.write_bytes(b'synthetic');model.chmod(0o600)
    observed=agent.get('/api/v1/models/managed-removal-context/'+MODEL,headers=auth(READ)).json()
    first=control.Proposal(request_id=str(uuid4()),model=MODEL,expected_identity=observed['identity'],expected_size_bytes=observed['size_bytes'])
    second=first.model_copy(update={'request_id':str(uuid4())})
    try:
        with Session(engine) as session:control.submit(first,session)
        with Session(engine) as session:control.accept(first.request_id,session)
        with Session(engine) as session:assert control.claim(first.request_id,session)[1]
        with Session(engine) as session:assert control.take(first.request_id,session)[0].status=='executing'
        with Session(engine) as session:assert control.submit(second,session).status=='pending'
        archive=tmp_path/'requests.zip';create_backup(tmp_path,archive)
        restored=tmp_path/'restored';restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert dict(db.execute('SELECT id,status FROM agent_model_removal_requests'))=={first.request_id:'uncertain',second.request_id:'expired'}
        assert model.read_bytes()==b'synthetic'
    finally:
        local.close();agent.close();engine.dispose()


@pytest.mark.skipif(not sys.platform.startswith('linux'),reason='Linux guarded removal')
def test_real_mcp_removes_only_reviewed_synthetic_model(tmp_path,monkeypatch):
    engine,_,_,local,agent = setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODEL_REMOVAL_WRITE_TOKEN',WRITE)
    model=model_path(tmp_path);model.write_bytes(b'synthetic');model.chmod(0o600)
    sibling=model.with_name(MODEL_IDS['yue2-3b-q5_k_m'].name);sibling.write_bytes(b'other');sibling.chmod(0o600)
    vae=model.with_name('YuE2-Vae-F32.gguf');vae.write_bytes(b'vae');vae.chmod(0o600)
    def port():
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
    ui,ap=port(),port()
    while ui==ap:ap=port()
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy()
    env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_LOCAL_UI_PORT=str(ui),NEWSRS_AGENT_MODEL_REMOVAL_READ_TOKEN=READ,NEWSRS_AGENT_MODEL_REMOVAL_WRITE_TOKEN=WRITE)
    ui_command=[sys.executable,'-m','uvicorn','newsrs.main:app','--host','127.0.0.1','--port',str(ui),'--no-proxy-headers']
    if os.environ.get('NEWSRS_MODEL_BROWSER_CONFIRM') == '1':
        web=backend.parent/'frontend/dist'
        bootstrap="import pathlib,uvicorn; from newsrs.main import app; from newsrs.local_ui import mount_web; app.state.desktop_origin="+repr(f'http://127.0.0.1:{ui}')+"; mount_web(app,pathlib.Path("+repr(str(web))+")); uvicorn.run(app,host='127.0.0.1',port="+str(ui)+",proxy_headers=False)"
        ui_command=[sys.executable,'-c',bootstrap]
    commands=[ui_command,
              [sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(ap),'--no-proxy-headers']]
    processes=[subprocess.Popen(command,cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for command in commands]
    try:
        for p,path,headers in [(ui,'/api/v1/health',{}),(ap,'/api/v1/model-removal/policy',auth(READ))]:
            for _ in range(150):
                if any(proc.poll() is not None for proc in processes):raise AssertionError('Service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{p}{path}',headers=headers),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(ap),'NEWSRS_AGENT_MODEL_REMOVAL_READ_TOKEN':READ,
                 'NEWSRS_AGENT_MODEL_REMOVAL_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'MODEL_REMOVAL_READ,MODEL_REMOVAL_WRITE'})
        async def scenario():
            async with Client(params) as mcp:
                observed=await mcp.call_tool('get_managed_model_removal_context',{'model':MODEL})
                assert not observed.is_error and observed.structured_content['state']=='present'
                request={'request_id':str(uuid4()),'model':MODEL,'expected_identity':observed.structured_content['identity'],
                         'expected_size_bytes':observed.structured_content['size_bytes']}
                pending=await mcp.call_tool('request_managed_model_removal',{'request':request})
                assert not pending.is_error and pending.structured_content['status']=='pending'
                assert (await mcp.call_tool('get_model_removal_request',{'request_id':request['request_id']})).structured_content==pending.structured_content
                assert (await mcp.call_tool('request_managed_model_removal',{'request':request})).structured_content==pending.structured_content
                assert (await mcp.call_tool('execute_managed_model_removal',{'request_id':request['request_id']})).is_error
                assert model.exists()
                if os.environ.get('NEWSRS_MODEL_BROWSER_CONFIRM') == '1':
                    subprocess.run(['node',str(backend.parent/'tools/probes/model_removal_real_confirm.cjs'),'--isolated-test-server',
                                    f'http://127.0.0.1:{ui}',request['request_id'],os.environ['NEWSRS_TEST_CHROMIUM']],env=os.environ.copy(),check=True,timeout=60)
                else:
                    with urlopen(Request(f'http://127.0.0.1:{ui}/api/v1/agent-model-removal/requests/{request["request_id"]}/accept',data=b''),timeout=30):pass
                assert model.exists()
                applied=await mcp.call_tool('execute_managed_model_removal',{'request_id':request['request_id']})
                assert not applied.is_error and applied.structured_content['status']=='completed' and applied.structured_content['removed_bytes']==9,applied
                assert (await mcp.call_tool('get_model_removal_request',{'request_id':request['request_id']})).structured_content==applied.structured_content
                assert not model.exists() and sibling.read_bytes()==b'other' and vae.read_bytes()==b'vae'
                assert (await mcp.call_tool('execute_managed_model_removal',{'request_id':request['request_id']})).structured_content==applied.structured_content
        asyncio.run(scenario())
    finally:
        for proc in processes:proc.terminate()
        for proc in processes:proc.wait(timeout=10)
        local.close();agent.close();engine.dispose()
