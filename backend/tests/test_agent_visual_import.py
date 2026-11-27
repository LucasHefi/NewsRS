import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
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
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import backup_bundle
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth, client
from test_visual_media import PNG

READ = 'q' * 43
WRITE = 'w' * 43

@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_IMPORT_READ_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_IMPORT_WRITE_TOKEN', WRITE)
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    return client()


def proposal(data=PNG):
    return {'id': str(uuid4()), 'title': 'Obrázek', 'size_bytes': len(data), 'sha256': sha256(data).hexdigest()}


def part(data, offset=0):
    return {'offset': offset, 'base64': base64.b64encode(data).decode(), 'sha256': sha256(data).hexdigest()}


def test_chunks_idempotency_scopes_and_completed_file(agent, tmp_path):
    request = proposal(); identifier = request['id']; base = '/api/v1/visual-imports'; target = base + '/' + identifier
    assert agent.get(target, headers=auth(WRITE)).status_code == 403
    assert agent.post(base, json=request, headers=auth(READ)).status_code == 403
    assert agent.post(base, json=request, headers=auth(WRITE)).json()['received_bytes'] == 0
    assert agent.get(base, headers=auth(READ)).json()['items'][0]['id'] == identifier
    assert agent.post(base, json={**request, 'title': 'jiný'}, headers=auth(WRITE)).status_code == 409
    first = part(PNG[:8]); assert agent.put(target+'/part', json=first, headers=auth(WRITE)).json()['received_bytes'] == 8
    assert agent.put(target+'/part', json=first, headers=auth(WRITE)).json()['received_bytes'] == 8
    assert agent.put(target+'/part', json=part(b'XXXXXXXX'), headers=auth(WRITE)).status_code == 409
    assert agent.put(target+'/part', json=part(PNG[9:], 9), headers=auth(WRITE)).status_code == 409
    stage = tmp_path/'visual-assets'/('.'+identifier+'.agent-part')
    with stage.open('ab') as output: output.write(b'uncommitted')
    assert agent.put(target+'/part', json=part(PNG[8:], 8), headers=auth(WRITE)).json()['received_bytes'] == len(PNG)
    assert stage.read_bytes() == PNG
    done = agent.post(target+'/complete', headers=auth(WRITE)); assert done.status_code == 200, done.text
    assert done.json()['status'] == 'completed' and done.json()['media_type'] == 'image/png'
    assert agent.post(target+'/complete', headers=auth(WRITE)).json() == done.json()
    assert agent.post(base, json=request, headers=auth(WRITE)).json() == done.json()
    assert agent.get(target, headers=auth(READ)).json() == done.json()
    assert (tmp_path/'visual-assets'/(identifier+'.bin')).read_bytes() == PNG
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM visual_assets').fetchone()[0] == 1


def test_recovery_of_published_orphan_and_cancel(agent, tmp_path):
    request = proposal(); identifier = request['id']; base = '/api/v1/visual-imports'; target = base+'/'+identifier
    agent.post(base, json=request, headers=auth(WRITE)); agent.put(target+'/part', json=part(PNG), headers=auth(WRITE))
    directory = tmp_path/'visual-assets'; stage = directory/('.'+identifier+'.agent-part'); final = directory/(identifier+'.bin')
    os.link(stage, final)  # crash after publication, before unlink and database commit
    result = agent.post(target+'/complete', headers=auth(WRITE))
    assert result.status_code == 200 and result.json()['status'] == 'completed' and not stage.exists()
    request2 = proposal(); target2 = base+'/'+request2['id']
    agent.post(base, json=request2, headers=auth(WRITE)); agent.put(target2+'/part', json=part(PNG[:8]), headers=auth(WRITE))
    assert agent.post(target2+'/cancel', headers=auth(WRITE)).json()['status'] == 'cancelled'
    assert not (directory/('.'+request2['id']+'.agent-part')).exists()
    assert agent.post(target2+'/cancel', headers=auth(WRITE)).status_code == 200
    assert agent.post(target2+'/complete', headers=auth(WRITE)).status_code == 409


def test_concurrent_repeat_and_bad_media(agent, tmp_path):
    request = proposal(); base = '/api/v1/visual-imports'; target = base+'/'+request['id']
    agent.post(base, json=request, headers=auth(WRITE))
    def write(_): return client().put(target+'/part', json=part(PNG), headers=auth(WRITE)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool: assert list(pool.map(write, range(2))) == [200, 200]
    def finish(_): return client().post(target+'/complete', headers=auth(WRITE)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool: assert list(pool.map(finish, range(2))) == [200, 200]
    invalid = b'not image'; request2 = proposal(invalid); target2 = base+'/'+request2['id']
    agent.post(base, json=request2, headers=auth(WRITE)); agent.put(target2+'/part', json=part(invalid), headers=auth(WRITE))
    assert agent.post(target2+'/complete', headers=auth(WRITE)).status_code == 415
    assert not (tmp_path/'visual-assets'/(request2['id']+'.bin')).exists()


def test_restore_expires_partial_but_preserves_completed(agent, tmp_path, monkeypatch):
    base='/api/v1/visual-imports'; complete=proposal(); partial=proposal()
    for request in (complete, partial): agent.post(base, json=request, headers=auth(WRITE))
    agent.put(base+'/'+complete['id']+'/part', json=part(PNG), headers=auth(WRITE))
    agent.post(base+'/'+complete['id']+'/complete', headers=auth(WRITE))
    agent.put(base+'/'+partial['id']+'/part', json=part(PNG[:8]), headers=auth(WRITE))
    archive=tmp_path/'backup.zip'; backup_bundle.create_backup(tmp_path,archive)
    dest=tmp_path/'restored'; backup_bundle.restore_backup(archive,dest); monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert agent.get(base+'/'+complete['id'],headers=auth(READ)).json()['status']=='completed'
    assert agent.get(base+'/'+partial['id'],headers=auth(READ)).json()['status']=='expired'
    assert (dest/'visual-assets'/(complete['id']+'.bin')).read_bytes()==PNG
    assert not (dest/'visual-assets'/('.'+partial['id']+'.agent-part')).exists()


def test_stdio_mcp_import(agent, tmp_path):
    with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1]; env=os.environ.copy(); env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    request=proposal(); target='/api/v1/visual-imports/'+request['id']
    try:
        for _ in range(150):
            if service.poll() is not None: raise AssertionError('agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}{target}',headers=auth(READ)),timeout=1): pass
            except URLError as error:
                if getattr(error, 'code', None) in (401,403,404): break
                time.sleep(.05)
            else: break
        else: raise AssertionError('agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VISUAL_IMPORT_READ_TOKEN':READ,'NEWSRS_AGENT_VISUAL_IMPORT_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'VISUAL_IMPORT_READ,VISUAL_IMPORT_WRITE'})
        async def scenario():
            async with Client(params) as mcp:
                start=await mcp.call_tool('begin_visual_import',{'data':request}); assert not start.is_error, start
                opened=await mcp.call_tool('list_open_visual_imports',{}); assert opened.structured_content['items'][0]['id']==request['id']
                chunk=await mcp.call_tool('write_visual_import_chunk',{'request_id':request['id'],'data':part(PNG)}); assert not chunk.is_error, chunk
                result=await mcp.call_tool('complete_visual_import',{'request_id':request['id']}); assert not result.is_error, result
                again=await mcp.call_tool('complete_visual_import',{'request_id':request['id']}); assert again.structured_content == result.structured_content
                status=await mcp.call_tool('get_visual_import',{'request_id':request['id']}); assert status.structured_content['status']=='completed'
                other=proposal()
                assert not (await mcp.call_tool('begin_visual_import',{'data':other})).is_error
                assert not (await mcp.call_tool('write_visual_import_chunk',{'request_id':other['id'],'data':part(PNG)})).is_error
                cancelled=await mcp.call_tool('cancel_visual_import',{'request_id':other['id']})
                assert not cancelled.is_error and cancelled.structured_content['status']=='cancelled'
                assert (await mcp.call_tool('cancel_visual_import',{'request_id':other['id']})).structured_content==cancelled.structured_content
                assert not (tmp_path/'visual-assets'/(other['id']+'.bin')).exists()
        asyncio.run(scenario())
        assert (tmp_path/'visual-assets'/(request['id']+'.bin')).read_bytes()==PNG
    finally: service.terminate(); service.wait(timeout=10)


def test_rejects_tampering_symlink_and_oversized_body(agent, tmp_path):
    request=proposal(); base='/api/v1/visual-imports'; target=base+'/'+request['id']
    agent.post(base,json=request,headers=auth(WRITE)); agent.put(target+'/part',json=part(PNG),headers=auth(WRITE))
    stage=tmp_path/'visual-assets'/('.'+request['id']+'.agent-part')
    with stage.open('r+b') as f:
        f.seek(8); f.write(b'x')
    assert agent.post(target+'/complete',headers=auth(WRITE)).status_code==409
    assert not (tmp_path/'visual-assets'/(request['id']+'.bin')).exists()
    assert agent.post(target+'/cancel',headers=auth(WRITE)).status_code==200
    second=proposal(); second_target=base+'/'+second['id']; agent.post(base,json=second,headers=auth(WRITE))
    innocent=tmp_path/'innocent'; innocent.write_bytes(b'unchanged')
    (tmp_path/'visual-assets'/('.'+second['id']+'.agent-part')).symlink_to(innocent)
    assert agent.put(second_target+'/part',json=part(PNG),headers=auth(WRITE)).status_code==409
    assert innocent.read_bytes()==b'unchanged'
    assert agent.put(second_target+'/part',content=b'x'*360000,headers=auth(WRITE)).status_code==413


def test_lost_result_after_publication_is_recoverable(agent, tmp_path, monkeypatch):
    from fastapi import HTTPException
    from newsrs import agent_visual_import
    request=proposal(); base='/api/v1/visual-imports'; target=base+'/'+request['id']
    agent.post(base,json=request,headers=auth(WRITE)); agent.put(target+'/part',json=part(PNG),headers=auth(WRITE))
    original=agent_visual_import._final_info
    def interrupted(*_args): raise HTTPException(409,'simulated interrupted transaction')
    monkeypatch.setattr(agent_visual_import,'_final_info',interrupted)
    assert agent.post(target+'/complete',headers=auth(WRITE)).status_code==409
    assert agent.get(target,headers=auth(READ)).json()['status']=='receiving'
    assert (tmp_path/'visual-assets'/(request['id']+'.bin')).read_bytes()==PNG
    monkeypatch.setattr(agent_visual_import,'_final_info',original)
    assert agent.post(target+'/complete',headers=auth(WRITE)).json()['status']=='completed'


def test_restore_from_0080(agent, tmp_path, monkeypatch):
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('DROP TABLE agent_vst3_recovery_requests');db.execute('DROP TABLE agent_vst3_recovery_policy');db.execute('DROP TABLE agent_vst3_render_requests');db.execute('DROP TABLE agent_vst3_render_policy');db.execute('DROP TABLE agent_vst3_scan_requests');db.execute('DROP TABLE agent_vst3_scan_policy');db.execute('DROP TABLE agent_vst3_setting_requests');db.execute('DROP TABLE agent_visual_delete_requests');db.execute('DROP TABLE agent_visual_delete_policy');db.execute('DROP TABLE agent_visual_imports')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0080_agent_music_start'")
    archive=tmp_path/'old.zip'; backup_bundle.create_backup(tmp_path,archive,source_schema='0080_agent_music_start')
    upgrade_database(tmp_path/'newsrs.sqlite3')
    assert agent.get('/api/v1/visual-imports',headers=auth(READ)).json()=={'items':[]}
    dest=tmp_path/'restored'; backup_bundle.restore_backup(archive,dest); monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert agent.get('/api/v1/visual-imports',headers=auth(READ)).json()=={'items':[]}
    with sqlite3.connect(dest/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'


def test_multi_chunk_at_maximum_part_size(agent, tmp_path):
    content=PNG + b'\x00'*(300000-len(PNG)); request=proposal(content)
    base='/api/v1/visual-imports'; target=base+'/'+request['id']; agent.post(base,json=request,headers=auth(WRITE))
    first=agent.put(target+'/part',json=part(content[:262144]),headers=auth(WRITE))
    assert first.status_code==200 and first.json()['received_bytes']==262144
    second=agent.put(target+'/part',json=part(content[262144:],262144),headers=auth(WRITE))
    assert second.status_code==200 and second.json()['received_bytes']==len(content)
    assert agent.post(target+'/complete',headers=auth(WRITE)).json()['status']=='completed'
    assert (tmp_path/'visual-assets'/(request['id']+'.bin')).read_bytes()==content


def test_corrupted_import_receipt_rejected_by_backup(agent, tmp_path):
    from newsrs.backup_bundle import BackupError
    request=proposal(); agent.post('/api/v1/visual-imports',json=request,headers=auth(WRITE))
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute("UPDATE agent_visual_imports SET id='not-a-uuid' WHERE id=?",(request['id'],))
    with pytest.raises(BackupError):
        backup_bundle.create_backup(tmp_path,tmp_path/'corrupt.zip')
