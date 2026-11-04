"""Disposable backend and simulated OBS for the output-comparison UI test."""
from pathlib import Path
import json, os, socket, sys
root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory.')
data = Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an absolute, existing and empty test directory.')
os.environ['NEWSRS_DATA_DIR'] = str(data)
sys.path[:0] = [str(root / 'backend'), str(root / 'backend/tests')]
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from test_obs_output_inspect import ProfileObs
import uvicorn
upgrade_database(data / 'newsrs.sqlite3')
with ProfileObs() as obs:
    listener=socket.socket(); listener.bind(('127.0.0.1',0)); listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin=origin; mount_web(app,root / 'frontend/dist')
    print(json.dumps({'origin':origin,'obs_port':obs.port}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
