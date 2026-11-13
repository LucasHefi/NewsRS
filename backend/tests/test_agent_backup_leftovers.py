"""Agent can inspect but not delete verification leftovers."""
import asyncio,os,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import backup_verify_cleanup as cleanup
from newsrs.agent_backup_leftovers import Page
from test_agent_audio_api import auth
from test_agent_backup_catalog import seed,TOKEN,OTHER

def test_agent_leftovers_safe_scoped_and_paginated(tmp_path,monkeypatch):
    engine,ordinary,api,root,_=seed(tmp_path,monkeypatch,0)
    try:
        for n in range(21):
            folder=root/f'.newsrs-verify-{n:08d}';folder.mkdir(mode=0o700)
            if n!=20:cleanup.mark(folder,'a'*32)
        path='/api/v1/backup-verification-leftovers'
        assert api.get(path).status_code==401 and api.get(path,headers=auth(OTHER)).status_code==403
        response=api.get(path,headers=auth(TOKEN));assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
        first=response.json();second=api.get(path+'?offset=20',headers=auth(TOKEN)).json()
        assert ordinary.get('/api/v1/backups/verification/leftovers').json()==first
        assert len(first['items'])==20 and first['next_offset']==20
        assert second['items'][0]['state']=='manual' and second['items'][0]['token'] is None
        assert str(tmp_path) not in response.text
        with cleanup.operation_lock(root):assert api.get(path,headers=auth(TOKEN)).status_code==409
        assert len(list(root.glob('.newsrs-verify-*')))==21
        with pytest.raises(ValueError):Page.model_validate({**first,'items':first['items']+[first['items'][0]]})
        with pytest.raises(ValueError):Page.model_validate({**first,'next_offset':1})
    finally:engine.dispose()

def test_real_mcp_reads_leftover_without_deleting(tmp_path,monkeypatch):
    engine,_,_,root,_=seed(tmp_path,monkeypatch,0)
    folder=root/'.newsrs-verify-12345678';folder.mkdir(mode=0o700);cleanup.mark(folder,'a'*32)
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_BACKUP_CATALOG_TOKEN=TOKEN)
    process=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/backup-verification-leftovers',headers=auth(TOKEN)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN':TOKEN,'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_CATALOG'})
        async def exercise():
            async with Client(params) as mcp:
                result=await mcp.call_tool('list_backup_verification_leftovers',{})
                assert not result.is_error and result.structured_content['items'][0]['state']=='ready'
                assert result.structured_content['items'][0]['name']==folder.name
                assert str(tmp_path) not in str(result.structured_content)
        asyncio.run(exercise());assert folder.exists()
    finally:process.terminate();process.wait(timeout=10);engine.dispose()

def test_unsupported_platform_is_reported_without_filesystem_access(monkeypatch):
    from fastapi import HTTPException
    from newsrs import agent_backup_leftovers
    monkeypatch.setattr(agent_backup_leftovers.sys,'platform','win32')
    with pytest.raises(HTTPException) as error:agent_backup_leftovers.list_candidates(0)
    assert error.value.status_code==501
