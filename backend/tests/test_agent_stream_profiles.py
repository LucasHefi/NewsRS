from concurrent.futures import ThreadPoolExecutor
import json
import httpx
import pytest
from uuid import uuid4
from mcp.server.mcpserver.exceptions import ToolError

from newsrs import mcp_audio_server as mcp
from newsrs.stream_profiles import Draft
from test_agent_audio_api import client, auth
from test_job_queue import fixture_queue

READ = 'r' * 43
WRITE = 'w' * 43
OTHER = 'z' * 43


def test_recoverable_profile_edits_and_backup(tmp_path, monkeypatch):
    import sqlite3
    from newsrs.backup_bundle import BackupError, create_backup, restore_backup
    _,engine,_,_,ordinary,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN',WRITE)
    api=client();profile=ordinary.post('/api/v1/stream-profiles',json={'name':'Profil','platform':'custom'}).json()
    path=f"/api/v1/stream-profiles/{profile['id']}/recoverable-edits"
    data={'request_id':str(uuid4()),'expected_revision':1,'draft':{**profile['draft'],'video_kbps':7000}}
    lookup='/api/v1/stream-profile-edit-receipts/'+data['request_id']
    try:
        assert api.post(path,headers=auth(READ),json=data).status_code==403
        assert api.get(lookup,headers=auth(WRITE)).status_code==403
        assert api.post(path,headers=auth(WRITE),json={**data,'draft':{'name':'Nedokončený','platform':'custom'}}).status_code==422
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:api.post(path,headers=auth(WRITE),json=data),range(2)))
        assert [r.status_code for r in results]==[200,200]
        receipt=results[0].json();assert results[1].json()==receipt and receipt['result']['revision']==2
        assert api.get(lookup,headers=auth(READ)).json()==receipt
        assert api.post(path,headers=auth(WRITE),json={**data,'draft':{**data['draft'],'video_kbps':8000}}).status_code==409
        assert api.post(path,headers=auth(WRITE),json={**data,'request_id':str(uuid4())}).status_code==409
        assert ordinary.put('/api/v1/stream-profiles/'+profile['id'],json={**data['draft'],'name':'Pozdější','expected_revision':2}).status_code==200
        assert api.post(path,headers=auth(WRITE),json=data).json()==receipt
        competitors=[{'request_id':str(uuid4()),'expected_revision':3,'draft':{**data['draft'],'name':name}} for name in ('První','Druhý')]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda request:api.post(path,headers=auth(WRITE),json=request),competitors))
        assert sorted(result.status_code for result in results)==[200,409]
        archive=tmp_path/'stream-backup.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert api.get(lookup,headers=auth(READ)).json()==receipt
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
            db.execute('UPDATE agent_stream_edit_receipts SET request_id=? WHERE request_id=?',('invalid',data['request_id']))
        with pytest.raises(BackupError): create_backup(tmp_path/'restored',tmp_path/'invalid.zip')
    finally: engine.dispose()


def test_previous_schema_restore_initializes_stream_edit_receipts(tmp_path,monkeypatch):
    import sqlite3
    from newsrs.backup_bundle import create_backup, restore_backup
    _,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts')
            db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0104_agent_lyric_edits'")
        archive=tmp_path/'old-profile.zip';create_backup(tmp_path,archive,source_schema='0104_agent_lyric_edits')
        restore_backup(archive,tmp_path/'restored-old')
        with sqlite3.connect(tmp_path/'restored-old'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
            assert db.execute('SELECT count(*) FROM agent_stream_edit_receipts').fetchone()==(0,)
    finally: engine.dispose()


def test_recoverable_profile_creation_race_history_and_restore(tmp_path, monkeypatch):
    from newsrs.backup_bundle import create_backup, restore_backup
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN',WRITE)
    api=client(); request={'profile_id':str(uuid4()),'draft':{'name':'Obnovitelný','platform':'custom'}}
    path='/api/v1/stream-profile-creations'
    try:
        assert api.post(path,headers=auth(READ),json=request).status_code==403
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda _:api.post(path,headers=auth(WRITE),json=request),range(2)))
        assert [r.status_code for r in responses]==[200,200]
        receipt=responses[0].json(); assert responses[1].json()==receipt and receipt['revision']==1
        assert api.post(path,headers=auth(WRITE),json={**request,'draft':{'name':'Jiný','platform':'custom'}}).status_code==409
        profile=api.get('/api/v1/stream-profiles/'+request['profile_id'],headers=auth(READ)).json()
        assert ordinary.put('/api/v1/stream-profiles/'+request['profile_id'],json={**profile['draft'],'name':'Pozdější','expected_revision':1}).status_code==200
        assert api.post(path,headers=auth(WRITE),json=request).json()==receipt
        assert api.get(f"/api/v1/stream-profiles/{request['profile_id']}/revisions/1",headers=auth(READ)).json()==receipt
        archive=tmp_path/'profile-backup.zip'; create_backup(tmp_path,archive); restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert api.post(path,headers=auth(WRITE),json=request).json()==receipt
    finally:
        engine.dispose()


def test_recoverable_profile_creation_actual_mcp_lost_response(tmp_path, monkeypatch):
    import asyncio, os, socket, subprocess, sys, time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request, urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN',WRITE)
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock: sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    flag=tmp_path/'profile-committed'
    script='''import os,sys,time
from pathlib import Path
from newsrs import agent_stream_history
original=agent_stream_history.create_recoverable
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():
  flag.write_text('committed');time.sleep(2)
 return result
agent_stream_history.create_recoverable=delayed
original_edit=agent_stream_history.edit_recoverable
def delayed_edit(*args,**kwargs):
 result=original_edit(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED']+'-edit')
 if not flag.exists():
  flag.write_text('committed');time.sleep(2)
 return result
agent_stream_history.edit_recoverable=delayed_edit
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/stream-profiles',headers=auth(READ)),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Service did not start')
        mcp_env={key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
        mcp_env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_AUDIO_PORT=str(port),NEWSRS_MCP_ALLOWED_SCOPES='STREAM_SETTINGS,STREAM_SETTINGS_WRITE')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
        async def exercise():
            args={'profile_id':str(uuid4()),'draft':{'name':'MCP profil','platform':'custom'}}
            async with Client(params) as mcp:
                pending=asyncio.create_task(mcp.call_tool('create_stream_profile_recoverable',args))
                for _ in range(100):
                    if flag.exists(): break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Profile not committed')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                found=await mcp.call_tool('get_stream_profile_revision',{'profile_id':args['profile_id'],'revision':1})
                assert not found.is_error and found.structured_content['draft']['name']=='MCP profil'
                replay=await mcp.call_tool('create_stream_profile_recoverable',args)
                assert not replay.is_error and replay.structured_content==found.structured_content
                assert (await mcp.call_tool('create_stream_profile_recoverable',{**args,'draft':{'name':'Jiné','platform':'custom'}})).is_error
                edit={'profile_id':args['profile_id'],'request':{'request_id':str(uuid4()),'expected_revision':1,
                      'draft':{**found.structured_content['draft'],'name':'Změněný MCP profil'}}}
                pending=asyncio.create_task(mcp.call_tool('update_stream_profile_recoverable',edit))
                for _ in range(100):
                    if Path(str(flag)+'-edit').exists(): break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Edit not committed')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                saved=await mcp.call_tool('get_stream_profile_edit_receipt',{'request_id':edit['request']['request_id']})
                assert not saved.is_error and saved.structured_content['result']['revision']==2
                again=await mcp.call_tool('update_stream_profile_recoverable',edit)
                assert not again.is_error and again.structured_content==saved.structured_content
                conflict={**edit,'request':{**edit['request'],'draft':{**edit['request']['draft'],'name':'Jiné'}}}
                assert (await mcp.call_tool('update_stream_profile_recoverable',conflict)).is_error
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and WRITE not in out+err


def test_agent_profiles_scopes_versions_validation_and_revocation(tmp_path, monkeypatch):
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN', READ)
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', WRITE)
        api = client(); url = '/api/v1/stream-profiles'
        payload = {'name': 'Test', 'platform': 'youtube'}
        assert api.get(url).status_code == 401
        assert api.get(url, headers=auth(WRITE)).status_code == 403
        assert api.post(url, headers=auth(READ), json=payload).status_code == 403
        assert api.get(url, headers=auth(OTHER)).status_code == 401
        assert api.post(url, headers={**auth(WRITE), 'Origin': 'http://127.0.0.1:5173'}, json=payload).status_code == 403
        assert client('192.0.2.3').get(url, headers=auth(READ)).status_code == 403
        invalid = api.post(url, headers=auth(WRITE), json={**payload, 'stream_key': 'sensitive-value'})
        assert invalid.status_code == 422 and 'sensitive-value' not in invalid.text
        created = api.post(url, headers=auth(WRITE), json=payload)
        assert created.status_code == 201 and created.headers['cache-control'] == 'private, no-store'
        profile = created.json(); identifier = profile['id']
        assert profile['revision'] == 1 and READ not in created.text and WRITE not in created.text
        assert api.get(url, headers=auth(READ)).json()[0] == profile
        assert api.get(url + '/capabilities', headers=auth(READ)).json()['obs'] == 'not_connected'
        validation = api.get(f'{url}/{identifier}/validation', headers=auth(READ)).json()
        assert validation['revision'] == 1 and validation['profile_id'] == identifier
        assert validation['validation']['applied'] is False and validation['validation']['obs'] == 'not_connected'
        update = {**profile['draft'], 'video_kbps': 7000, 'expected_revision': 1}
        assert api.put(f'{url}/{identifier}', headers=auth(READ), json=update).status_code == 403
        partial = {'name': 'Test', 'platform': 'youtube', 'video_kbps': 7000, 'expected_revision': 1}
        assert api.put(f'{url}/{identifier}', headers=auth(WRITE), json=partial).status_code == 422
        assert api.get(f'{url}/{identifier}', headers=auth(READ)).json() == profile
        assert api.put(f'{url}/{identifier}', headers=auth(WRITE), json=update).json()['revision'] == 2
        assert api.put(f'{url}/{identifier}', headers=auth(WRITE), json=update).status_code == 409
        assert api.get(f'{url}/{identifier}', headers=auth(READ)).json()['draft']['video_kbps'] == 7000
        assert len(ordinary.get(f'{url}/{identifier}/history').json()) == 2
        assert api.get(url + '/..%2fpasswd', headers=auth(READ)).status_code in (404, 422)
        assert api.post(f'{url}/{identifier}/apply', headers=auth(WRITE), json={}).status_code in (404, 405)
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', OTHER)
        assert api.put(f'{url}/{identifier}', headers=auth(WRITE), json=update).status_code == 401
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', READ)
        assert api.get(url, headers=auth(READ)).status_code == 503
    finally:
        engine.dispose()


def test_simultaneous_agent_profile_edits_reject_stale_version(tmp_path, monkeypatch):
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', WRITE)
        original = ordinary.post('/api/v1/stream-profiles', json={'name': 'Test', 'platform': 'kick'}).json()
        api = client(); url = '/api/v1/stream-profiles/' + original['id']
        def update(bitrate):
            return api.put(url, headers=auth(WRITE), json={**original['draft'], 'video_kbps': bitrate, 'expected_revision': 1}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(update, (4000, 5000))) == [200, 409]
        assert len(ordinary.get(url + '/history').json()) == 2
    finally:
        engine.dispose()


def test_mcp_profile_write_never_retries_or_leaks_token(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', WRITE)
    real_client = httpx.Client; seen = []
    def handler(request):
        seen.append(request)
        raise httpx.ReadTimeout('secret ' + WRITE, request=request)
    monkeypatch.setattr(mcp.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError) as error:
        mcp.create_stream_profile(Draft(name='Test', platform='custom'))
    assert len(seen) == 1 and seen[0].method == 'POST' and seen[0].url.host == '127.0.0.1'
    assert WRITE not in str(error.value) and 'ověřte aktuální stav' in str(error.value)


def test_mcp_rejects_wrong_profile_or_malformed_write_response(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', WRITE)
    real_client = httpx.Client
    asked = '00000000-0000-0000-0000-000000000001'
    wrong = '00000000-0000-0000-0000-000000000002'
    profile = {'id': wrong, 'revision': 1, 'created_at': '2026-11-03T00:00:00Z',
               'updated_at': '2026-11-03T00:00:00Z', 'draft': Draft(name='Test', platform='custom').model_dump()}
    def handler(request):
        body = json.dumps([profile] if len(request.url.params) else profile).encode()
        return httpx.Response(200, stream=httpx.ByteStream(body))
    monkeypatch.setattr(mcp.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError, match='neodpovídá'):
        mcp.get_stream_profile(asked)
    profile['id'] = 'not-a-uuid'
    with pytest.raises(ToolError):
        mcp.list_stream_profiles()
    def bad_write(_request):
        return httpx.Response(201, stream=httpx.ByteStream(json.dumps({**profile, 'secret': WRITE}).encode()))
    monkeypatch.setattr(mcp.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(bad_write), **kwargs))
    with pytest.raises(ToolError) as error:
        mcp.create_stream_profile(Draft(name='Test', platform='custom'))
    assert WRITE not in str(error.value) and 'ověřte aktuální stav' in str(error.value)
