import asyncio
from datetime import datetime, timedelta, timezone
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
from mcp.server.mcpserver.exceptions import ToolError
from test_agent_audio_api import auth, client
from test_obs_vst import FakeVstObs, SOURCE_ID

READ='V'*43
OTHER='Q'*43


def test_read_scope_source_fence_and_redaction(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_OUTPUT_READ_TOKEN',OTHER)
    api=client();base='/api/v1/obs/vst';body={'source_name':'Test audio','source_uuid':SOURCE_ID}
    assert api.get(base+'/sources').status_code==401
    assert api.get(base+'/sources',headers=auth(OTHER)).status_code==403
    assert api.get(base+'/sources',headers=auth(READ)).status_code==503
    assert api.post(base+'/inspect',headers=auth(READ),json={**body,'password':'test-password'}).status_code==422
    assert client('192.0.2.1').get(base+'/sources',headers=auth(READ)).status_code==403
    with FakeVstObs() as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_PORT',str(obs.port));monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_PASSWORD','test-password')
        source=api.get(base+'/sources',headers=auth(READ));assert source.status_code==200 and source.headers['cache-control']=='private, no-store'
        assert source.json()['sources']==[{'source_name':'Test audio','source_uuid':SOURCE_ID,'input_kind':'ffmpeg_source'}]
        response=api.post(base+'/inspect',headers=auth(READ),json=body);assert response.status_code==200
        view=response.json(); assert view['source_uuid']==SOURCE_ID and view['filters'][0]['plugin']=='compressor.so'
        assert not view['stream_active'] and not view['recording_active']
        assert 'private-state' not in response.text and '/fake/' not in response.text and 'test-password' not in response.text
        assert 'SetSourceFilterEnabled' not in obs.requests and 'OpenInputFiltersDialog' not in obs.requests
        obs.source_id='7d9fdd79-2544-48cc-a5b9-3414fc730c44'
        assert api.post(base+'/inspect',headers=auth(READ),json=body).status_code==409
    monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_READ_TOKEN',OTHER)
    assert api.get(base+'/sources',headers=auth(OTHER)).status_code==503


def test_actual_mcp_reads_synthetic_obs_and_rejects_wrong_source(tmp_path):
    backend=Path(__file__).resolve().parents[1]
    with FakeVstObs() as obs:
        with socket.socket() as reserve:reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
        env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_OBS_VST_READ_TOKEN=READ,
            NEWSRS_AGENT_OBS_VST_PORT=str(obs.port),NEWSRS_AGENT_OBS_VST_PASSWORD='test-password')
        script="from newsrs.agent_audio_api import app\nimport sys,uvicorn\nuvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)"
        process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs/vst/sources',headers=auth(READ)),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
                env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_VST_READ_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_VST_READ'})
            async def exercise():
                async with Client(params) as mcp:
                    tools={t.name:t for t in (await mcp.list_tools()).tools}
                    assert set(tools)=={'list_obs_vst_sources','inspect_obs_vst_source','get_obs_vst_policy','get_obs_vst_dialog_policy','get_obs_vst_request'}
                    assert all(item.annotations.read_only_hint for item in tools.values())
                    sources=await mcp.call_tool('list_obs_vst_sources',{})
                    assert not sources.is_error and sources.structured_content['sources'][0]['source_uuid']==SOURCE_ID
                    args={'source_name':'Test audio','source_uuid':SOURCE_ID}
                    inspected=await mcp.call_tool('inspect_obs_vst_source',args)
                    assert not inspected.is_error and inspected.structured_content['filters'][0]['plugin']=='compressor.so'
                    assert 'private-state' not in str(inspected.structured_content) and 'test-password' not in str(inspected.structured_content)
                    assert (await mcp.call_tool('inspect_obs_vst_source',{**args,'source_uuid':'7d9fdd79-2544-48cc-a5b9-3414fc730c44'})).is_error
                    assert (await mcp.call_tool('get_obs_output_profile',{})).is_error
            asyncio.run(exercise())
            assert 'SetSourceFilterEnabled' not in obs.requests and 'OpenInputFiltersDialog' not in obs.requests
        finally:
            process.terminate();stdout,stderr=process.communicate(timeout=10)
        assert READ not in stdout+stderr and 'test-password' not in stdout+stderr


def test_mcp_rejects_stale_inventory(monkeypatch):
    from newsrs import mcp_audio_server as mcp
    from newsrs.agent_obs_vst import Sources
    stale=Sources(observed_at=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),sources=[],truncated=False)
    monkeypatch.setattr(mcp,'_json_response',lambda *args:stale)
    with pytest.raises(ToolError):mcp.list_obs_vst_sources()
