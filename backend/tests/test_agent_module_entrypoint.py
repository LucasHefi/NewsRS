"""The documented module entry point must register the complete agent API."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from newsrs.migrate import upgrade_database


def test_module_entrypoint_registers_late_routes(tmp_path):
    backend=Path(__file__).resolve().parents[1]
    upgrade_database(tmp_path/'newsrs.sqlite3')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    news='n'*43;visual='v'*43
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_NEWS_TOKEN=news,NEWSRS_AGENT_VISUAL_ASSETS_READ_TOKEN=visual)
    process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        def read(path,token):
            with urlopen(Request(f'http://127.0.0.1:{port}'+path,headers={'Authorization':f'Bearer {token}'}),timeout=2) as response:
                return response.status,response.read()
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent process stopped')
            try:
                status,_=read('/api/v1/feed-delete-policy',news)
                break
            except HTTPError as error:
                if error.code==404:raise AssertionError('Module entry point omitted feed-delete routes') from error
                raise
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent process unavailable')
        assert status==200
        status,body=read('/api/v1/visual-assets/capabilities',visual)
        assert status==200 and b'{' in body
    finally:
        process.terminate();process.wait(timeout=10)


def test_module_entrypoint_registers_all_imported_http_routes(monkeypatch):
    """Inspect the routes at the instant the module starts serving."""
    import runpy
    import uvicorn
    from newsrs.agent_audio_api import app as imported_app

    def routes(app):
        return {(route.path,method) for route in app.routes for method in getattr(route,'methods',set())}

    expected=routes(imported_app)
    captured=[]
    monkeypatch.setattr(sys,'argv',['newsrs.agent_audio_api','--port','18766'])
    monkeypatch.setattr(uvicorn,'run',lambda app,**kwargs:captured.append(routes(app)))
    runpy.run_module('newsrs.agent_audio_api',run_name='__main__')
    assert captured==[expected]
