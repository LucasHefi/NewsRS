import asyncio
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request,urlopen

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from pydantic import ValidationError
from newsrs import access_events,agent_access_history
from newsrs.backup_bundle import create_backup,restore_backup
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

TOKEN='H'*43
OTHER='A'*43
REF='a'*32

def setup(tmp_path,monkeypatch):
    db,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_ACCESS_HISTORY_TOKEN',TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_ACTIVITY_TOKEN',OTHER)
    return db,engine,client()

def test_agent_access_history_is_scoped_paginated_and_restored(tmp_path,monkeypatch):
    db,engine,api=setup(tmp_path,monkeypatch)
    try:
        for action,ref in [('login_accepted',REF),('login_rejected',None),('logout',REF),('login_limited',None)]:
            assert access_events.record_access_event(db,action,ref)
        url='/api/v1/access-events'
        assert api.get(url).status_code==401 and api.get(url,headers=auth(OTHER)).status_code==403
        first=api.get(url,headers=auth(TOKEN),params={'limit':2})
        assert first.status_code==200 and first.headers['cache-control']=='private, no-store'
        page=first.json();assert [e['action'] for e in page['events']]==['login_limited','logout']
        assert page['events'][1]['session_ref']==REF and page['next_before']==page['events'][-1]['id']
        assert access_events.record_access_event(db,'login_error')
        second=api.get(url,headers=auth(TOKEN),params={'limit':2,'before':page['next_before']}).json()
        assert [e['action'] for e in second['events']]==['login_rejected','login_accepted'] and second['next_before'] is None
        assert api.get(url,headers=auth(TOKEN),params={'limit':26}).status_code==422
        assert api.get(url,headers=auth(TOKEN),params={'before':0}).status_code==422
        archive=tmp_path/'access.zip';create_backup(tmp_path,archive)
        restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        assert api.get(url,headers=auth(TOKEN)).json()['events'][0]['action']=='login_error'
    finally:api.close();engine.dispose()

def test_access_page_rejects_malformed_and_conflicting_data():
    event={'id':2,'created_at':'2026-11-12T12:00:00.000000Z','action':'login_accepted','session_ref':REF}
    agent_access_history.Page.model_validate({'events':[event],'next_before':2})
    for page in ({'events':[event,event],'next_before':None},
                 {'events':[event],'next_before':1},
                 {'events':[{**event,'session_ref':None}],'next_before':None},
                 {'events':[{**event,'created_at':'invalid'}],'next_before':None},
                 {'events':[{**event,'session_ref':'not-a-reference'}],'next_before':None}):
        with pytest.raises(ValidationError):agent_access_history.Page.model_validate(page)

def test_real_stdio_mcp_access_history_pagination(tmp_path,monkeypatch):
    db,engine,api=setup(tmp_path,monkeypatch)
    assert access_events.record_access_event(db,'login_accepted',REF)
    assert access_events.record_access_event(db,'logout',REF)
    assert access_events.record_access_event(db,'login_rejected')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    process=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/access-events',headers=auth(TOKEN)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('service unavailable')
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_ACCESS_HISTORY_TOKEN':TOKEN,'NEWSRS_MCP_ALLOWED_SCOPES':'ACCESS_HISTORY'})
        async def scenario():
            async with Client(options) as mcp:
                tools={item.name:item for item in (await mcp.list_tools()).tools}
                assert set(tools)=={'list_access_history'} and tools['list_access_history'].annotations.read_only_hint
                first=await mcp.call_tool('list_access_history',{'limit':2})
                assert not first.is_error and [e['action'] for e in first.structured_content['events']]==['login_rejected','logout']
                assert access_events.record_access_event(db,'login_error')
                second=await mcp.call_tool('list_access_history',{'limit':2,'before':first.structured_content['next_before']})
                assert not second.is_error and [e['action'] for e in second.structured_content['events']]==['login_accepted']
                assert (await mcp.call_tool('list_access_history',{'before':True})).is_error
        asyncio.run(scenario())
    finally:
        process.terminate();out,err=process.communicate(timeout=10)
        assert TOKEN not in out+err
        api.close();engine.dispose()


def test_corrupt_access_record_fails_closed_without_echo(tmp_path,monkeypatch):
    db,engine,api=setup(tmp_path,monkeypatch)
    try:
        assert access_events.record_access_event(db,'login_accepted',REF)
        with sqlite3.connect(db) as connection:
            connection.execute('PRAGMA ignore_check_constraints=ON')
            connection.execute("UPDATE access_events SET session_ref='synthetic-invalid-secret'")
        response=api.get('/api/v1/access-events',headers=auth(TOKEN))
        assert response.status_code==500 and 'synthetic-invalid-secret' not in response.text
    finally:api.close();engine.dispose()
