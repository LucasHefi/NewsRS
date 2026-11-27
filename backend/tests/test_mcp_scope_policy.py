import asyncio
from pathlib import Path
import sys
import subprocess

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError

from newsrs.agent_audio_api import TOKENS
from newsrs.mcp_audio_server import mcp
from newsrs.mcp_scope_policy import SCOPES, TOOL_SCOPES, allowed_scopes


def test_every_registered_tool_has_an_existing_api_scope(monkeypatch):
    monkeypatch.delenv('NEWSRS_MCP_ALLOWED_SCOPES', raising=False)
    registered = {tool.name for tool in mcp._tool_manager.list_tools()}
    assert registered == set(TOOL_SCOPES)
    assert {scope.lower() for scope in SCOPES} <= set(TOKENS)
    assert {tool.name for tool in asyncio.run(mcp.list_tools())} == registered


def test_scoped_catalogue_and_direct_calls_fail_closed(monkeypatch):
    monkeypatch.setenv('NEWSRS_MCP_ALLOWED_SCOPES', 'NEWS,PROMPTS')
    visible = {tool.name for tool in asyncio.run(mcp.list_tools())}
    assert visible == {name for name, scope in TOOL_SCOPES.items() if scope in {'NEWS', 'PROMPTS'}}
    assert 'list_articles' in visible and 'decide_article' not in visible
    with pytest.raises(ToolError, match='není v tomto místním MCP povolen'):
        asyncio.run(mcp.call_tool('decide_article', {}))
    with pytest.raises(ToolError, match='není v tomto místním MCP povolen'):
        asyncio.run(mcp.call_tool('unknown_new_tool', {}))


@pytest.mark.parametrize('raw', ['news', 'NEWS, NEWS_WRITE', 'NEWS,', 'NEWS,NEWS', 'NEWS,INVALID'])
def test_bad_allowlist_rejects_discovery_and_calls(monkeypatch, raw):
    monkeypatch.setenv('NEWSRS_MCP_ALLOWED_SCOPES', raw)
    with pytest.raises(ToolError, match='není platné'):
        asyncio.run(mcp.list_tools())
    with pytest.raises(ToolError, match='není platné'):
        asyncio.run(mcp.call_tool('list_feeds', {}))


def test_empty_allowlist_denies_all(monkeypatch):
    monkeypatch.setenv('NEWSRS_MCP_ALLOWED_SCOPES', '')
    assert allowed_scopes() == frozenset()
    assert asyncio.run(mcp.list_tools()) == []
    with pytest.raises(ToolError, match='není v tomto místním MCP povolen'):
        asyncio.run(mcp.call_tool('list_feeds', {}))


def test_real_stdio_client_cannot_call_hidden_write_tool():
    backend = Path(__file__).resolve().parents[1]
    params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'],
        env={'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS', 'PYTHONPATH':str(backend)}, cwd=backend)

    async def exercise():
        async with Client(params) as client:
            tools = {item.name for item in (await client.list_tools()).tools}
            assert tools == {name for name, scope in TOOL_SCOPES.items() if scope == 'NEWS'}
            result = await client.call_tool('decide_article', {'article_id':'00000000-0000-4000-8000-000000000001',
                'decision':'selected', 'expected_revision_id':'00000000-0000-4000-8000-000000000002', 'expected_sequence':0})
            assert result.is_error
            assert 'povolen' in str(result.content)
    asyncio.run(asyncio.wait_for(exercise(), timeout=30))


def test_real_stdio_client_sees_full_registered_catalogue():
    backend = Path(__file__).resolve().parents[1]
    params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'],
        env={'PYTHONPATH':str(backend)}, cwd=backend)

    async def exercise():
        async with Client(params) as client:
            tools = (await client.list_tools()).tools
            assert len(tools) == len(TOOL_SCOPES)
            assert {item.name for item in tools} == set(TOOL_SCOPES)
    asyncio.run(asyncio.wait_for(exercise(), timeout=30))


def test_documented_mcp_index_matches_registry_and_test_mentions():
    root = Path(__file__).resolve().parents[2]
    subprocess.run([sys.executable, str(root / 'tools/generate_mcp_index.py'), '--check'],
                   cwd=root, check=True, timeout=30)
