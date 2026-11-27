from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from test_agent_audio_api import auth
from test_agent_jobs import setup, READ, WRITE, CANCEL


def test_recoverable_cancellation_race_replay_and_backup(tmp_path, monkeypatch):
    path, engine, queue, _, api, data, _ = setup(tmp_path, monkeypatch)
    try:
        job_id = api.post('/api/v1/jobs', headers=auth(WRITE), json=data).json()['job_id']
        owned = queue.claim()
        request_id = str(uuid4()); url = '/api/v1/job-cancellations/' + request_id
        body = {'job_id':job_id, 'expected_status':'running', 'expected_sequence':2}
        assert api.get(url, headers=auth(READ)).status_code == 404
        assert api.post(url, headers=auth(READ), json=body).status_code == 403
        assert api.get(url, headers=auth(CANCEL)).status_code == 403
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: api.post(url, headers=auth(CANCEL), json=body), range(2)))
        assert [r.status_code for r in responses] == [200, 200]
        receipt = responses[0].json()
        assert responses[1].json() == receipt == {'request_key':request_id, 'job_id':job_id,
            'expected_status':'running', 'expected_sequence':2, 'result_status':'cancel_requested',
            'result_sequence':3, 'changed':True}
        assert api.post(url, headers=auth(CANCEL), json={**body, 'expected_sequence':1}).status_code == 409
        assert api.post('/api/v1/job-cancellations/'+str(uuid4()), headers=auth(CANCEL), json=body).status_code == 409
        assert queue.acknowledge_cancel(job_id, owned.token).status == 'cancelled'
        assert api.post(url, headers=auth(CANCEL), json=body).json() == receipt
        no_op_id = str(uuid4()); no_op = api.post('/api/v1/job-cancellations/'+no_op_id, headers=auth(CANCEL),
            json={'job_id':job_id,'expected_status':'cancelled','expected_sequence':4}).json()
        assert no_op['changed'] is False and no_op['result_sequence'] == 4
        archive=tmp_path/'backup.zip'; create_backup(tmp_path, archive); restore_backup(archive, tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert api.get(url, headers=auth(READ)).json() == receipt
        assert api.post(url, headers=auth(CANCEL), json=body).json() == receipt
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
            db.execute('DROP TRIGGER agent_job_cancellations_no_update')
            db.execute("UPDATE agent_job_cancellations SET result_status='cancelled' WHERE request_key=?",(request_id,))
        with pytest.raises(BackupError): create_backup(tmp_path/'restored',tmp_path/'invalid.zip')
    finally: engine.dispose()


def test_cancellation_receipt_insert_failure_rolls_back_transition(tmp_path, monkeypatch):
    path, engine, queue, _, api, data, _ = setup(tmp_path, monkeypatch)
    try:
        job_id = api.post('/api/v1/jobs',headers=auth(WRITE),json=data).json()['job_id']
        with sqlite3.connect(path) as db:
            db.execute("CREATE TRIGGER fail_receipt BEFORE INSERT ON agent_job_cancellations BEGIN SELECT RAISE(ABORT,'fail'); END")
        failing = TestClient(api.app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
        request_id=str(uuid4()); url='/api/v1/job-cancellations/'+request_id
        body={'job_id':job_id,'expected_status':'queued','expected_sequence':1}
        assert failing.post(url,headers=auth(CANCEL),json=body).status_code == 500
        assert queue.get(job_id).status == 'queued'
        assert api.get(url,headers=auth(READ)).status_code == 404
        with sqlite3.connect(path) as db: db.execute('DROP TRIGGER fail_receipt')
        assert api.post(url,headers=auth(CANCEL),json=body).json()['result_status']=='cancelled'
    finally: engine.dispose()


@pytest.mark.parametrize('corruption', ['missing_agent_origin', 'wrong_predecessor', 'wrong_result'])
def test_corrupt_receipt_never_confirms_or_replays(tmp_path, monkeypatch, corruption):
    path, engine, queue, _, api, data, _ = setup(tmp_path, monkeypatch)
    try:
        job_id=api.post('/api/v1/jobs',headers=auth(WRITE),json=data).json()['job_id']
        url='/api/v1/job-cancellations/'+str(uuid4())
        body={'job_id':job_id,'expected_status':'queued','expected_sequence':1}
        assert api.post(url,headers=auth(CANCEL),json=body).status_code == 200
        with sqlite3.connect(path) as db:
            if corruption == 'missing_agent_origin':
                db.execute('DELETE FROM generation_job_agent_events WHERE event_id=(SELECT id FROM generation_job_events WHERE job_id=? AND sequence=2)',(job_id,))
            elif corruption == 'wrong_predecessor':
                db.execute("UPDATE generation_job_events SET event='started' WHERE job_id=? AND sequence=1",(job_id,))
            else:
                db.execute("UPDATE generation_job_events SET event='cancel_requested' WHERE job_id=? AND sequence=2",(job_id,))
        assert api.get(url,headers=auth(READ)).status_code == 409
        assert api.post(url,headers=auth(CANCEL),json=body).status_code == 409
        assert queue.get(job_id).status == 'cancelled'
        with pytest.raises(BackupError): create_backup(tmp_path,tmp_path/'invalid.zip')
    finally: engine.dispose()


def test_restore_previous_schema(tmp_path, monkeypatch):
    path, engine, _, _, _, _, _ = setup(tmp_path, monkeypatch)
    try:
        with sqlite3.connect(path) as db:
            db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations')
            db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0106_agent_prompt_creation'")
        archive=tmp_path/'old.zip'; create_backup(tmp_path,archive,source_schema='0106_agent_prompt_creation')
        restore_backup(archive,tmp_path/'restored')
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
            assert db.execute('SELECT count(*) FROM agent_job_cancellations').fetchone()==(0,)
    finally: engine.dispose()


def test_real_mcp_recovers_lost_cancellation_response(tmp_path, monkeypatch):
    import asyncio, os, socket, subprocess, sys, time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request, urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    _, engine, _, _, api, data, _ = setup(tmp_path, monkeypatch)
    job_id=api.post('/api/v1/jobs',headers=auth(WRITE),json=data).json()['job_id']
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    flag=tmp_path/'cancel_committed'
    script='''import os,sys,time
from pathlib import Path
from newsrs import agent_jobs
original=agent_jobs.cancel_recoverable
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists(): flag.write_text('committed'); time.sleep(2)
 return result
agent_jobs.cancel_recoverable=delayed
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
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/jobs',headers=auth(READ)),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Service did not start')
        mcp_env={key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
        mcp_env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_AUDIO_PORT=str(port),NEWSRS_MCP_ALLOWED_SCOPES='JOBS,JOBS_CANCEL')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
        async def exercise():
            args={'request_key':str(uuid4()),'job_id':job_id,'expected_status':'queued','expected_sequence':1}
            async with Client(params) as mcp:
                pending=asyncio.create_task(mcp.call_tool('cancel_music_job_recoverable',args))
                for _ in range(100):
                    if flag.exists(): break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Cancellation not committed')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                found=await mcp.call_tool('get_music_job_cancellation',{'request_key':args['request_key']})
                assert not found.is_error and found.structured_content['result_status']=='cancelled'
                replay=await mcp.call_tool('cancel_music_job_recoverable',args)
                assert not replay.is_error and replay.structured_content==found.structured_content
                assert (await mcp.call_tool('cancel_music_job_recoverable',{**args,'expected_sequence':2})).is_error
                with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
                    db.execute('DELETE FROM generation_job_agent_events WHERE event_id=(SELECT id FROM generation_job_events WHERE job_id=? AND sequence=2)',(job_id,))
                assert (await mcp.call_tool('get_music_job_cancellation',{'request_key':args['request_key']})).is_error
                assert (await mcp.call_tool('cancel_music_job_recoverable',args)).is_error
        asyncio.run(exercise())
    finally:
        process.terminate(); out,err=process.communicate(timeout=10); engine.dispose()
    assert READ not in out+err and WRITE not in out+err and CANCEL not in out+err
