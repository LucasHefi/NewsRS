"""Check malformed histories through an actual stdio MCP client and HTTP service."""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen
from mcp import Client
from mcp.client.stdio import StdioServerParameters


def test_stdio_rejects_wrong_interval_and_impossible_aggregate():
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    script='''from fastapi import FastAPI
from datetime import datetime,timezone
app=FastAPI()
@app.get('/api/v1/obs-metrics')
def metrics(minutes:int,bucket_seconds:int):
 coverage={'bitrate_kbps':0,'fps':1,'frame_deltas':1,'cpu_percent':0,'memory_percent':0,'gpu_percent':0,'gpu_memory_percent':0}
 now=datetime.now(timezone.utc);returned_bucket=60 if bucket_seconds==61 else bucket_seconds
 start=datetime.fromtimestamp(int(now.timestamp())//returned_bucket*returned_bucket,timezone.utc).isoformat()
 sample={'start':start,'segment':'00000000-0000-0000-0000-000000000000','state':'active','samples':1,'bitrate_kbps':None,'fps':30.0,'skipped_delta':0,'frames_delta':30001 if bucket_seconds==62 else 100,'cpu_percent':None,'memory_percent':None,'gpu_percent':None,'gpu_memory_percent':None,'coverage':coverage}
 return {'retention_days':7,'max_samples':65000,'bucket_seconds':returned_bucket,'observed_until':now.isoformat(),'source':'OBS broker a místní systém','samples':[sample]}
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env={**os.environ,'PYTHONPATH':str(backend)}
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Synthetic service stopped')
            try:
                with urlopen(f'http://127.0.0.1:{port}/api/v1/obs-metrics?minutes=60&bucket_seconds=60',timeout=.5): pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Synthetic service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_METRICS_TOKEN':'4'*43,
            'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_METRICS'})
        async def exercise():
            async with Client(params) as client:
                valid=await client.call_tool('get_obs_metrics',{'minutes':60,'bucket_seconds':60})
                assert not valid.is_error and valid.structured_content['samples'][0]['frames_delta']==100
                assert (await client.call_tool('get_obs_metrics',{'minutes':60,'bucket_seconds':61})).is_error
                assert (await client.call_tool('get_obs_metrics',{'minutes':60,'bucket_seconds':62})).is_error
        asyncio.run(exercise())
    finally:
        process.terminate();process.communicate(timeout=10)
