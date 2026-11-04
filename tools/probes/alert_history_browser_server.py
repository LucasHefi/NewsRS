"""Serve a disposable database and deterministic alert readings for browser tests."""
from pathlib import Path
import os
import socket
import sys

root = Path(__file__).resolve().parents[2]
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(root/'backend'))).resolve(strict=True)
web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', str(root/'frontend/dist'))).resolve(strict=True)
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory.')
data = Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an absolute, existing and empty directory.')
os.environ['NEWSRS_DATA_DIR'] = str(data)
sys.path.insert(0,str(backend))
import newsrs
from newsrs import alert_history, alerts, obs_alert_history
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web/'index.html').is_file():
    raise SystemExit('Expected backend or web build is unavailable.')
upgrade_database(data/'newsrs.sqlite3')
alert_history.POLL_SECONDS = 0.3
state = {'disk': 5*alerts.GIB}
alerts.disk_available = lambda: state['disk']
alerts.gpu_conditions = lambda *_: ('unknown', None, None)
if os.environ.get('NEWSRS_TEST_OBS_ALERTS') == '1':
    from datetime import datetime, timezone
    obs_alert_history.POLL_SECONDS = .3
    os.environ['NEWSRS_OBS_BROKER_SOCKET'] = '/tmp/synthetic-broker'
    obs_state = {'active': True, 'fail': False}
    async def simulated_obs():
        if obs_state['fail']: raise RuntimeError('synthetic failure')
        return {'active':obs_state['active'], 'reconnecting':False, 'checked_at':datetime.now(timezone.utc).isoformat()}
    obs_alert_history.get_broker_snapshot = simulated_obs
    @app.post('/test-only/obs/{level}')
    def test_obs(level: str):
        obs_state.update(active=level == 'active', fail=level == 'fail')
        return {'ok':True}
@app.post('/test-only/disk/{level}')
def test_disk(level: str):
    if level not in ('low','normal'):
        return {'ok':False}
    state['disk'] = 100*alerts.MIB if level=='low' else 5*alerts.GIB
    return {'ok':True}
listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin=origin;mount_web(app,web)
print(origin,flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
