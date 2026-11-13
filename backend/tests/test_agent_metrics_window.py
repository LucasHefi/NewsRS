"""Actual stdio MCP rejects history buckets outside the requested time window."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Thread

from mcp import Client
from mcp.client.stdio import StdioServerParameters


def test_mcp_metric_window_accepts_boundary_buckets_and_rejects_outside():
    class Handler(BaseHTTPRequestHandler):
        start = '2026-11-13T11:00:00Z'
        def do_GET(self):
            bucket = {'start':self.start, 'segment':'00000000-0000-0000-0000-000000000001',
                'state':'active', 'samples':1, 'bitrate_kbps':1000.0, 'fps':30.0,
                'skipped_delta':0, 'frames_delta':300, 'cpu_percent':None, 'memory_percent':None,
                'gpu_percent':None, 'gpu_memory_percent':None,
                'coverage':{'bitrate_kbps':1,'fps':1,'frame_deltas':1,'cpu_percent':0,
                            'memory_percent':0,'gpu_percent':0,'gpu_memory_percent':0}}
            raw = json.dumps({'retention_days':7,'max_samples':65000,'bucket_seconds':60,
                'observed_until':'2026-11-13T12:00:57Z', 'source':'OBS broker a místní systém',
                'samples':[bucket]}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True);thread.start()
    backend = Path(__file__).resolve().parents[1]
    params = StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
        env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(server.server_port),
             'NEWSRS_AGENT_OBS_METRICS_TOKEN':'m'*43,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_METRICS'})
    async def exercise():
        async with Client(params) as mcp:
            for stamp, accepted in [('2026-11-13T11:00:00Z',True),('2026-11-13T12:01:00Z',True),
                                    ('2026-11-13T10:59:00Z',False),('2026-11-13T12:02:00Z',False)]:
                Handler.start=stamp
                result=await mcp.call_tool('get_obs_metrics',{'minutes':60,'bucket_seconds':60})
                assert result.is_error is not accepted, (stamp,result)
                if accepted: assert result.structured_content['samples'][0]['start'].startswith(stamp[:19])
    try:asyncio.run(exercise())
    finally:server.shutdown();server.server_close();thread.join(timeout=5)
