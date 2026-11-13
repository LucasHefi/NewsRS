"""Exercise policy discovery end-to-end against a migrated disposable database."""
import asyncio
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs.mcp_scope_policy import TOOL_SCOPES
from newsrs.migrate import upgrade_database


def test_real_mcp_policy_discovery_and_read_only_inventories(tmp_path):
    policies = {
        'get_backup_cleanup_policy':[{}], 'get_engine_import_policy':[{}], 'get_feed_refresh_policy':[{}],
        'get_hls_control_policy':[{'action':a} for a in ('start','stop','skip','effect-bypass')],
        'get_local_control_policy':[{}], 'get_manual_transfer_cancel_policy':[{}],
        'get_model_partial_discard_policy':[{}], 'get_model_removal_policy':[{}],
        'get_model_source_policy':[{}], 'get_music_start_policy':[{}], 'get_obs_scene_create_policy':[{}],
        'get_obs_vst_policy':[{}], 'get_provider_change_policy':[{'action':'save'},{'action':'delete'}],
        'get_session_policy':[{}], 'get_visual_control_policy':[{'action':'start'},{'action':'stop'}],
        'get_vst3_live_check_policy':[{}], 'get_vst3_preview_policy':[{}],
        'get_vst3_recovery_policy':[{'action':'recover'},{'action':'discard'}],
        'get_vst3_render_policy':[{}], 'get_vst3_scan_policy':[{}],
        'get_vst3_snapshot_delete_policy':[{}], 'get_work_link_cleanup_policy':[{}],
    }
    inventories = ['list_backup_uploads','list_vst3_preview_cleanup']
    names = [*policies,*inventories]
    scopes = {TOOL_SCOPES[name] for name in names}
    tokens = {'NEWSRS_AGENT_'+scope+'_TOKEN':secrets.token_urlsafe(32) for scope in scopes}
    backend=Path(__file__).resolve().parents[1]
    data=tmp_path/'data';data.mkdir(mode=0o700);upgrade_database(data/'newsrs.sqlite3')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env={key:value for key,value in os.environ.items()
         if not (key.startswith('NEWSRS_AGENT_') and key.endswith('_TOKEN'))}
    env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(data),**tokens)
    server=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1',
                             '--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,
                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(200):
            if server.poll() is not None:raise AssertionError('Disposable agent service stopped')
            try:
                request=Request(f'http://127.0.0.1:{port}/api/v1/permission-check/NEWS',
                                headers={'Authorization':'Bearer '+tokens['NEWSRS_AGENT_NEWS_TOKEN']})
                with urlopen(request,timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Disposable agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),
                 'NEWSRS_MCP_ALLOWED_SCOPES':','.join(sorted(scopes)),**tokens})
        async def exercise():
            async with Client(params) as mcp:
                for name, variants in policies.items():
                    for arguments in variants:
                        result=await mcp.call_tool(name,arguments)
                        assert not result.is_error,(name,arguments,result)
                        assert result.structured_content['mode'] in ('review','direct')
                        assert isinstance(result.structured_content['revision'],int)
                for name in inventories:
                    result=await mcp.call_tool(name,{})
                    assert not result.is_error,(name,result)
                    assert isinstance(result.structured_content,dict)
        asyncio.run(exercise())
    finally:
        server.terminate();server.wait(timeout=10)
