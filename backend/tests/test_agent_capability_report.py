"""Actual stdio MCP exposes only locally allowed scope configuration."""
import asyncio
import socket
import sys
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from test_agent_audio_api import auth, client

def test_every_agent_api_scope_is_classified_for_mcp_or_internal_bridge():
    from newsrs.agent_audio_api import TOKENS
    from newsrs.mcp_scope_policy import SCOPES
    api_scopes={name.upper() for name in TOKENS}
    # These are service-to-bridge credentials, not user-facing agent tools.
    internal={'PLAYBACK','VISUAL'}
    assert SCOPES <= api_scopes
    assert api_scopes-SCOPES == internal
    assert all(TOKENS[scope.lower()]=='NEWSRS_AGENT_'+scope+'_TOKEN' for scope in SCOPES)


def test_permission_endpoint_checks_only_requested_scope(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_WORKFLOW_TOKEN','w'*43)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN','n'*43)
    api=client()
    response=api.get('/api/v1/permission-check/NEWS',headers=auth('n'*43))
    assert response.status_code==200 and response.json()=={'scope':'NEWS','authorized':True}
    assert response.headers['cache-control']=='private, no-store'
    assert api.get('/api/v1/permission-check/NEWS',headers=auth('w'*43)).status_code==403
    assert api.get('/api/v1/permission-check/NEWS',headers=auth('x'*43)).status_code==401
    assert api.get('/api/v1/permission-check/news',headers=auth('n'*43)).status_code==404
    assert api.get('/api/v1/permission-check/UNKNOWN',headers=auth('n'*43)).status_code==404
    assert api.get('/api/v1/permission-check/NEWS',headers={**auth('n'*43),'Origin':'https://example.test'}).status_code==403


def test_scoped_capability_report_uses_only_local_configuration():
    backend=Path(__file__).resolve().parents[1]
    workflow='w'*43
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
        'PYTHONPATH':str(backend),'NEWSRS_MCP_ALLOWED_SCOPES':'WORKFLOW,NEWS,NEWS_WRITE',
        'NEWSRS_AGENT_WORKFLOW_TOKEN':workflow,'NEWSRS_AGENT_NEWS_TOKEN':'invalid',
        'NEWSRS_AGENT_NEWS_WRITE_TOKEN':'z'*43})
    async def exercise():
        async with Client(params) as client:
            tools={x.name for x in (await client.list_tools()).tools}
            result=await client.call_tool('get_agent_capabilities',{})
            assert not result.is_error
            report=result.structured_content
            assert report['server_permissions_verified'] is False
            scopes={entry['scope']:entry for entry in report['scopes']}
            assert set(scopes)=={'WORKFLOW','NEWS','NEWS_WRITE'}
            assert scopes['WORKFLOW']['token_format_valid'] is True
            assert scopes['NEWS']['token_format_valid'] is False
            assert scopes['NEWS_WRITE']['token_format_valid'] is True
            assert set(name for entry in scopes.values() for name in entry['tools'])==tools
            assert workflow not in str(report) and 'z'*43 not in str(report)
    asyncio.run(exercise())


def test_missing_local_workflow_token_fails_closed():
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
        'PYTHONPATH':str(backend),'NEWSRS_MCP_ALLOWED_SCOPES':'WORKFLOW',
        'NEWSRS_AGENT_WORKFLOW_TOKEN':'bad'})
    async def exercise():
        async with Client(params) as client:
            assert (await client.call_tool('get_agent_capabilities',{})).is_error
    asyncio.run(exercise())


def test_policy_cannot_be_bypassed_by_direct_tool_call():
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
        'PYTHONPATH':str(backend),'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS',
        'NEWSRS_AGENT_WORKFLOW_TOKEN':'w'*43})
    async def exercise():
        async with Client(params) as client:
            assert 'get_agent_capabilities' not in {tool.name for tool in (await client.list_tools()).tools}
            assert (await client.call_tool('get_agent_capabilities',{})).is_error
    asyncio.run(exercise())


def test_unrestricted_report_matches_entire_mcp_catalogue():
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
        'PYTHONPATH':str(backend),'NEWSRS_AGENT_WORKFLOW_TOKEN':'w'*43})
    async def exercise():
        async with Client(params) as client:
            names={tool.name for tool in (await client.list_tools()).tools}
            report=await client.call_tool('get_agent_capabilities',{})
            assert not report.is_error
            scopes=report.structured_content['scopes']
            assert len(scopes)>10
            assert {name for scope in scopes for name in scope['tools']}==names
            assert all(scope['token_format_valid']==(scope['scope']=='WORKFLOW') for scope in scopes)
    asyncio.run(exercise())


def test_offline_service_does_not_confirm_permission():
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1',0))
        port=reservation.getsockname()[1]
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_MCP_ALLOWED_SCOPES':'WORKFLOW',
            'NEWSRS_AGENT_WORKFLOW_TOKEN':'w'*43})
        async def exercise():
            async with Client(params) as client:
                local=await client.call_tool('get_agent_capabilities',{})
                assert not local.is_error and local.structured_content['server_permissions_verified'] is False
                check=await client.call_tool('check_agent_permission',{'scope':'WORKFLOW'})
                assert check.is_error
        asyncio.run(exercise())
