"""Serve the real UI against a synthetic OBS with mutable test settings."""
from pathlib import Path
import json, os, socket, sys
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory.')
data=Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an absolute, existing and empty test directory.')
os.environ['NEWSRS_DATA_DIR']=str(data)
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
if not (backend/'newsrs/obs_stream_control.py').is_file() or not (web/'index.html').is_file():
    raise SystemExit('Expected backend and web files.')
sys.path[:0]=[str(backend),str(root/'backend/tests')]
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from test_obs_stream_control import FakeStreamObs
import uvicorn
upgrade_database(data/'newsrs.sqlite3')
with FakeStreamObs() as obs:
    @app.post('/__test/change-destination')
    def change_destination():
        obs.service['streamServiceSettings']['key']='changed-private-test-key'
        return {'changed':True}
    @app.post('/__test/unsupported')
    def unsupported():
        obs.service_supported=False
        return {'changed':True}
    @app.post('/__test/activate')
    def activate():
        obs.active=True;obs.duration=1000;obs.bytes=5000
        return {'changed':True}
    @app.get('/__test/counts')
    def counts():
        return {'starts':obs.requests.count('StartStream'),'stops':obs.requests.count('StopStream')}
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin=origin;mount_web(app,web)
    print(json.dumps({'origin':origin,'obs_port':obs.port}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
