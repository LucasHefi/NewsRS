from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

import pytest
from test_agent_audio_api import auth
from test_agent_lyrics import READ, WRITE, payload, seed
from newsrs.backup_bundle import BackupError, create_backup, restore_backup


def test_replay_concurrency_noop_and_restore(tmp_path, monkeypatch):
    ui, api, _, articles, _ = seed(tmp_path, monkeypatch)
    created = api.post('/api/v1/lyrics', headers=auth(WRITE), json=payload(articles)).json()
    doc, original = created['document_id'], created['original_revision_id']
    path=f'/api/v1/lyrics/{doc}/recoverable-edits'
    data={'request_id':str(uuid4()), 'expected_revision_id':original, 'title':'Změněný text', 'body':'Nová sloka'}
    assert api.post(path,headers=auth(READ),json=data).status_code==403
    assert api.get('/api/v1/lyric-edit-receipts/'+data['request_id'],headers=auth(WRITE)).status_code==403
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _: api.post(path,headers=auth(WRITE),json=data), range(2)))
    assert [r.status_code for r in responses]==[200,200]
    receipt=responses[0].json()
    assert responses[1].json()==receipt and receipt['changed'] and receipt['status']=='draft'
    assert api.get('/api/v1/lyric-edit-receipts/'+data['request_id'],headers=auth(READ)).json()==receipt
    assert api.post(path,headers=auth(WRITE),json={**data,'body':'Jiný obsah'}).status_code==409
    assert api.post(path,headers=auth(WRITE),json={**data,'request_id':str(uuid4())}).status_code==409
    no_change={**data,'request_id':str(uuid4()),'expected_revision_id':receipt['result_revision_id']}
    unchanged=api.post(path,headers=auth(WRITE),json=no_change).json()
    assert not unchanged['changed'] and unchanged['result_revision_id']==receipt['result_revision_id']
    assert ui.post(f'/api/v1/lyrics/{doc}/revisions',json={'expected_revision_id':receipt['result_revision_id'],'title':'Pozdější','body':'Jiná sloka'}).status_code==200
    assert api.post(path,headers=auth(WRITE),json=data).json()==receipt
    assert api.post(path,headers=auth(WRITE),json=no_change).json()==unchanged
    archive=tmp_path/'backup.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    assert api.get('/api/v1/lyric-edit-receipts/'+data['request_id'],headers=auth(READ)).json()==receipt
    assert api.post(path,headers=auth(WRITE),json=no_change).json()==unchanged
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
        db.execute('UPDATE agent_lyric_edit_receipts SET title=? WHERE request_id=?',('poškozeno',data['request_id']))
    with pytest.raises(BackupError): create_backup(tmp_path/'restored',tmp_path/'bad.zip')


def test_previous_schema_restore_initializes_receipts(tmp_path, monkeypatch):
    seed(tmp_path,monkeypatch)
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0103_agent_scene_library'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0103_agent_scene_library');restore_backup(archive,tmp_path/'restored')
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
        assert db.execute('SELECT count(*) FROM agent_lyric_edit_receipts').fetchone()==(0,)


def test_distinct_concurrent_edits_and_approved_noop(tmp_path, monkeypatch):
    ui, api, _, articles, _ = seed(tmp_path, monkeypatch)
    created=api.post('/api/v1/lyrics',headers=auth(WRITE),json=payload(articles)).json()
    doc, original=created['document_id'],created['original_revision_id']
    assert ui.post(f'/api/v1/lyrics/{doc}/approval',json={'expected_revision_id':original}).status_code==200
    current=api.get(f'/api/v1/lyrics/{doc}',headers=auth(READ)).json()['current']
    path=f'/api/v1/lyrics/{doc}/recoverable-edits'
    noop={'request_id':str(uuid4()),'expected_revision_id':current['id'],'title':current['title'],'body':current['body']}
    result=api.post(path,headers=auth(WRITE),json=noop).json()
    assert not result['changed'] and result['status']=='approved'
    choices=[{**noop,'request_id':str(uuid4()),'body':body} for body in ('První nová sloka','Druhá nová sloka')]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda request:api.post(path,headers=auth(WRITE),json=request),choices))
    assert sorted(response.status_code for response in responses)==[200,409]
    assert api.post(path,headers=auth(WRITE),json=noop).json()==result
    assert api.get('/api/v1/lyric-edit-receipts/invalid',headers=auth(READ)).status_code==422


def test_actual_mcp_recovery_after_lost_response(tmp_path, monkeypatch):
    import asyncio, os, socket, subprocess, sys, time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request, urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _, api, _, articles, _ = seed(tmp_path,monkeypatch)
    created=api.post('/api/v1/lyrics',headers=auth(WRITE),json=payload(articles)).json()
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    flag=tmp_path/'committed'
    script='''import os,sys,time
from pathlib import Path
from newsrs import agent_audio_api
original=agent_audio_api.recoverable_lyric_edit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():
  flag.write_text('committed');time.sleep(2)
 return result
agent_audio_api.recoverable_lyric_edit=delayed
import uvicorn
uvicorn.run(agent_audio_api.app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/lyrics',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        mcp_env={key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
        mcp_env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_AUDIO_PORT=str(port),NEWSRS_MCP_ALLOWED_SCOPES='LYRICS,LYRICS_WRITE')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
        async def exercise():
            args={'document_id':created['document_id'],'expected_revision_id':created['original_revision_id'],
                  'title':'MCP úprava','body':'Nový text','request_id':str(uuid4())}
            async with Client(params) as mcp:
                pending=asyncio.create_task(mcp.call_tool('edit_lyric_draft_recoverable',args))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Edit did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                found=await mcp.call_tool('get_lyric_edit_receipt',{'request_id':args['request_id']})
                assert not found.is_error,found
                receipt=found.structured_content
                assert receipt['request_id']==args['request_id'] and receipt['changed']
                replay=await mcp.call_tool('edit_lyric_draft_recoverable',args)
                assert not replay.is_error and replay.structured_content==receipt
                collision=await mcp.call_tool('edit_lyric_draft_recoverable',{**args,'body':'Jiný text'})
                assert collision.is_error
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10)
    assert READ not in out+err and WRITE not in out+err


def test_actual_mcp_creation_receipt_after_lost_response(tmp_path, monkeypatch):
    import asyncio, os, socket, subprocess, sys, time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request, urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _, api, _, articles, _ = seed(tmp_path, monkeypatch)
    data = payload(articles)
    backend = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    flag = tmp_path / 'creation-committed'
    script = '''import os,sys,time
from pathlib import Path
from newsrs import agent_audio_api
original=agent_audio_api.agent_lyric_create
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():
  flag.write_text('committed');time.sleep(2)
 return result
agent_audio_api.agent_lyric_create=delayed
import uvicorn
uvicorn.run(agent_audio_api.app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env = os.environ.copy(); env.update(NEWSRS_DATA_DIR=str(tmp_path), PYTHONPATH=str(backend), NEWSRS_TEST_COMMITTED=str(flag))
    process = subprocess.Popen([sys.executable, '-c', script, str(port)], cwd=backend, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/lyrics', headers=auth(READ)), timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Service did not start')
        mcp_env = {key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
        mcp_env.update(PYTHONPATH=str(backend), NEWSRS_AGENT_AUDIO_PORT=str(port), NEWSRS_MCP_ALLOWED_SCOPES='LYRICS,LYRICS_WRITE')
        params = StdioServerParameters(command=sys.executable, args=['-m','newsrs.mcp_audio_server'], cwd=backend, env=mcp_env)
        async def exercise():
            async with Client(params) as mcp:
                pending = asyncio.create_task(mcp.call_tool('create_lyric_draft', data))
                for _ in range(100):
                    if flag.exists(): break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Creation did not commit')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                found = await mcp.call_tool('get_lyric_creation_receipt', {'request_key':data['request_key']})
                assert not found.is_error, found
                receipt = found.structured_content
                assert receipt['request_key'] == data['request_key']
                replay = await mcp.call_tool('create_lyric_draft', data)
                assert not replay.is_error and not replay.structured_content['created']
                assert replay.structured_content['document_id'] == receipt['document_id']
                assert replay.structured_content['original_revision_id'] == receipt['original_revision_id']
                collision = await mcp.call_tool('create_lyric_draft', {**data, 'body':'Jiný text'})
                assert collision.is_error
        asyncio.run(exercise())
    finally:
        process.terminate(); out, err = process.communicate(timeout=10)
    assert READ not in out+err and WRITE not in out+err
