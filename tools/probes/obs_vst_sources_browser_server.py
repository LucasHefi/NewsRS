"""Run disposable NewsRS and a controllable synthetic OBS for browser tests."""
from pathlib import Path
import json,os,socket,sys
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected --disposable-test-data and an empty directory.')
data=Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):raise SystemExit('Expected an absolute, existing and empty test directory.')
os.environ['NEWSRS_DATA_DIR']=str(data)
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
sys.path[:0]=[str(backend),str(root/'backend/tests')]
import newsrs
if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web/'index.html').is_file():
    raise SystemExit('Expected backend or web build is unavailable.')
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from test_obs_vst import FakeVstObs
import uvicorn
upgrade_database(data/'newsrs.sqlite3')
with FakeVstObs() as obs:
    @app.post('/test-only/change-vst-source')
    def change_source():
        obs.source_id=str(uuid4())
        return {'source_id':obs.source_id}
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin=origin;mount_web(app,web)
    print(json.dumps({'origin':origin,'obs_port':obs.port,'source_id':obs.source_id}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
