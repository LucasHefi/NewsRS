import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request,urlopen

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from newsrs import agent_vst3_inventory as inventory,vst3_api,vst3_snapshot_cleanup
from newsrs.agent_hls_status import _dataset_tag
from newsrs.main import app
from test_agent_audio_api import auth
from test_agent_model_removal_context import setup
from test_vst3_snapshot_cleanup import orphan

STATUS='E'*43
SNAPSHOTS='F'*43


def test_local_inventory_distinguishes_unavailable_busy_and_snapshot_states(tmp_path,monkeypatch):
    engine,_,_,old,agent=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_VST3_STATUS_TOKEN',STATUS);monkeypatch.setenv('NEWSRS_AGENT_VST3_SNAPSHOT_READ_TOKEN',SNAPSHOTS)
    ui=TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234));tag=_dataset_tag()
    monkeypatch.setattr(vst3_api,'_available',lambda:False)
    monkeypatch.setattr(vst3_snapshot_cleanup,'list_snapshots',lambda:{'supported':True,'busy':True,'items':[],'truncated':False})
    try:
        assert ui.post('/api/v1/agent-vst3-inventory/bridge',json={'dataset_tag':tag,'kind':'status'}).json()['available'] is False
        busy=ui.post('/api/v1/agent-vst3-inventory/bridge',json={'dataset_tag':tag,'kind':'snapshots'}).json()
        assert busy['busy'] is True and busy['items']==[]
        assert ui.post('/api/v1/agent-vst3-inventory/bridge',json={'dataset_tag':'0'*64,'kind':'snapshots'}).status_code==409
        assert agent.get('/api/v1/vst3-inventory/status',headers=auth(SNAPSHOTS)).status_code==403
        assert agent.get('/api/v1/vst3-inventory/snapshots',headers=auth(STATUS)).status_code==403
    finally:ui.close();old.close();agent.close();engine.dispose()


@pytest.mark.parametrize('body',[
    {'supported':False,'busy':False,'truncated':False,'items':[{'name':'newsrs-vst3-snapshot-abcdefgh','state':'ready','token':'a'*32,'size_bytes':2}],'observed_at':time.time()},
    {'supported':True,'busy':False,'truncated':False,'items':[{'name':'newsrs-vst3-snapshot-abcdefgh','state':'manual','token':'a'*32,'size_bytes':2}],'observed_at':time.time()},
    {'supported':True,'busy':False,'truncated':False,'items':[],'observed_at':0},
    {'supported':True,'busy':False,'truncated':False,'items':[],'observed_at':time.time(),'unexpected':'private'},
])
def test_forged_inventory_is_not_accepted(tmp_path,monkeypatch,body):
    engine,_,_,ui,agent=setup(tmp_path,monkeypatch);real=httpx.Client
    def handler(_):return httpx.Response(200,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(json.dumps(body).encode()))
    monkeypatch.setattr(inventory.httpx,'Client',lambda **kw:real(transport=httpx.MockTransport(handler),**kw))
    try:
        with pytest.raises(HTTPException) as error:inventory.call('snapshots')
        assert error.value.status_code==503
    finally:ui.close();agent.close();engine.dispose()


def test_real_mcp_reads_synthetic_local_inventory(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    ready=orphan(tmp_path,'abcdefgh')
    manual=tmp_path/'newsrs-vst3-snapshot-ijklmnop';manual.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_AGENT_VST3_STATUS_TOKEN',STATUS);monkeypatch.setenv('NEWSRS_AGENT_VST3_SNAPSHOT_READ_TOKEN',SNAPSHOTS)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='''from newsrs import vst3_api,vst3_flatpak
vst3_api._available=lambda:True
vst3_flatpak.in_flatpak=lambda:True
from newsrs.main import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),
               subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/vst3-inventory/status',auth(STATUS))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_VST3_STATUS_TOKEN':STATUS,
            'NEWSRS_AGENT_VST3_SNAPSHOT_READ_TOKEN':SNAPSHOTS,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_STATUS,VST3_SNAPSHOT_READ'})
        async def scenario():
            async with Client(params) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools}=={'get_vst3_host_status','list_vst3_snapshots',
                    'get_vst3_snapshot_delete_context','get_vst3_snapshot_delete_policy','get_vst3_snapshot_delete_request'}
                assert (await mcp.call_tool('get_vst3_host_status',{})).structured_content['available'] is True
                page=(await mcp.call_tool('list_vst3_snapshots',{})).structured_content
                assert page['supported'] and not page['busy'] and page['items'][0]['size_bytes']==42
                assert page['items'][1]['state']=='manual' and page['items'][1]['size_bytes'] is None
        asyncio.run(scenario())
        assert ready.is_dir() and manual.is_dir()
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
        local.close();agent.close();engine.dispose()
