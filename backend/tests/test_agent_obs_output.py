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
from test_obs_output_inspect import ProfileObs

READ='D'*43
OTHER='E'*43


def test_output_profile_scope_redaction_and_fail_closed(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_OBS_OUTPUT_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_STATUS_TOKEN',OTHER)
    api=client(); url='/api/v1/obs/output-profile'
    assert api.get(url).status_code==401
    assert api.get(url,headers=auth(OTHER)).status_code==403
    assert api.get(url,headers=auth(READ)).status_code==503
    assert client('192.0.2.1').get(url,headers=auth(READ)).status_code==403
    assert api.get(url,headers={**auth(READ),'Origin':'http://localhost'}).status_code==403
    with ProfileObs() as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_OUTPUT_PORT',str(obs.port))
        monkeypatch.setenv('NEWSRS_AGENT_OBS_OUTPUT_PASSWORD','test-password')
        result=api.get(url,headers=auth(READ));data=result.json()
        assert result.status_code==200 and result.headers['cache-control']=='private, no-store'
        assert data['supported'] and data['video_kbps']==6000 and data['audio_kbps']==160
        assert 'test-password' not in result.text and 'currentProfileName' not in result.text
        assert set(obs.requests)=={'GetVersion','GetProfileList','GetProfileParameter'}
    with ProfileObs(unsupported=True) as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_OUTPUT_PORT',str(obs.port))
        assert api.get(url,headers=auth(READ)).json()=={'supported':False}
    with ProfileObs(change='value') as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_OUTPUT_PORT',str(obs.port))
        assert api.get(url,headers=auth(READ)).status_code==409
    monkeypatch.setenv('NEWSRS_AGENT_OBS_OUTPUT_READ_TOKEN',OTHER)
    assert api.get(url,headers=auth(OTHER)).status_code==503


def test_real_mcp_reads_fake_obs_without_credentials_in_client(tmp_path):
    backend=Path(__file__).resolve().parents[1]
    with ProfileObs() as obs, socket.socket() as reservation:
        reservation.bind(('127.0.0.1',0));port=reservation.getsockname()[1]
        reservation.close()
        env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_OBS_OUTPUT_READ_TOKEN=READ,
            NEWSRS_AGENT_OBS_OUTPUT_PORT=str(obs.port),NEWSRS_AGENT_OBS_OUTPUT_PASSWORD='test-password')
        script='''from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
        process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None: raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs/output-profile',headers=auth(READ)),timeout=2): pass
                    break
                except URLError: time.sleep(.05)
            else: raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
                env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_OUTPUT_READ_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_OUTPUT_READ'})
            async def exercise():
                async with Client(params) as mcp:
                    listed={t.name:t for t in (await mcp.list_tools()).tools}
                    assert set(listed)=={'get_obs_output_profile'} and listed['get_obs_output_profile'].annotations.read_only_hint
                    result=await mcp.call_tool('get_obs_output_profile',{})
                    assert not result.is_error and result.structured_content.get('result',{}).get('video_kbps')==6000, result.structured_content
                    assert 'test-password' not in str(result.structured_content)
                    obs.unsupported=True
                    unsupported=await mcp.call_tool('get_obs_output_profile',{})
                    assert not unsupported.is_error and unsupported.structured_content=={'result':{'supported':False}}
                    assert (await mcp.call_tool('get_obs_status',{})).is_error
            asyncio.run(exercise())
            assert set(obs.requests)=={'GetVersion','GetProfileList','GetProfileParameter'}
        finally:
            process.terminate();stdout,stderr=process.communicate(timeout=10)
        assert READ not in stdout+stderr and 'test-password' not in stdout+stderr


def test_mcp_rejects_stale_profile(monkeypatch):
    from newsrs import mcp_audio_server as mcp
    from newsrs.agent_obs_output import OutputProfile
    value=OutputProfile(supported=True,mode='simple',obs_version=None,encoder=None,video_codec=None,video_kbps=None,
        audio_codec=None,audio_kbps=None,audio_track=None,audio_sample_rate=None,audio_channels=None,multitrack_video=None,
        observed_at=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat())
    monkeypatch.setattr(mcp,'_json_response',lambda *args:value)
    with pytest.raises(ToolError):mcp.get_obs_output_profile()
    from newsrs.agent_obs_output import adapter
    with pytest.raises(ValueError): adapter.validate_python({'supported':0})
    with pytest.raises(ValueError): adapter.validate_python({**value.model_dump(),'mode':'advanced','video_kbps':6000})
