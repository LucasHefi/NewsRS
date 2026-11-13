"""Platform support is a bounded description, not an authorization check."""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs.agent_platform_support import PlatformSupport, platform_support
from test_agent_audio_api import auth, client

TOKEN='w'*43

@pytest.mark.parametrize('platform,system,backup,visual',[
    ('linux','linux','implemented','implemented'),
    ('win32','windows','unsupported','unsupported'),
    ('darwin','other','unsupported','unknown'),
])
def test_platform_limits_and_consistency(platform,system,backup,visual):
    report=platform_support(platform)
    assert report.platform==system and report.backup_create==report.backup_read_bytes==report.backup_verify==report.backup_restore==backup
    assert report.work_link_cleanup==report.orphan_results_audio==backup
    assert report.dataset_selection_change==report.text_plugin_registry==report.visual_bridge_control==backup
    assert report.visual_import==report.visual_delete==visual
    assert report.permissions_verified is False and report.dependencies_verified is False
    with pytest.raises(ValueError):PlatformSupport.model_validate({**report.model_dump(),'backup_restore':'unknown'})
    with pytest.raises(ValueError):PlatformSupport.model_validate({**report.model_dump(),'work_link_cleanup':'unknown'})
    for field in ('dataset_selection_change','text_plugin_registry','visual_bridge_control'):
        with pytest.raises(ValueError):PlatformSupport.model_validate({**report.model_dump(),field:'unknown'})
    with pytest.raises(ValueError):PlatformSupport.model_validate({**report.model_dump(),'permissions_verified':True})

def test_platform_endpoint_requires_workflow_scope(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_WORKFLOW_TOKEN',TOKEN);monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN','n'*43)
    api=client();path='/api/v1/platform-support'
    assert api.get(path).status_code==401
    assert api.get(path,headers=auth('n'*43)).status_code==403
    result=api.get(path,headers=auth(TOKEN))
    assert result.status_code==200 and result.headers['cache-control']=='private, no-store'
    assert result.json()==platform_support().model_dump()
    assert api.get(path,headers={**auth(TOKEN),'Origin':'https://example.test'}).status_code==403

def test_actual_mcp_reads_platform_of_agent_service(tmp_path):
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_WORKFLOW_TOKEN=TOKEN)
    process=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/platform-support',headers=auth(TOKEN)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_WORKFLOW_TOKEN':TOKEN,'NEWSRS_MCP_ALLOWED_SCOPES':'WORKFLOW'})
        async def exercise():
            async with Client(params) as mcp:
                assert 'get_agent_platform_support' in {tool.name for tool in (await mcp.list_tools()).tools}
                result=await mcp.call_tool('get_agent_platform_support',{})
                assert not result.is_error and result.structured_content==platform_support().model_dump()
                assert TOKEN not in str(result.structured_content)
        asyncio.run(exercise())
    finally:process.terminate();process.wait(timeout=10)
