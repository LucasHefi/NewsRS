"""Disposable authenticated UI server for the session browser integration test."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected disposable test data.')
data = Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-session-real-') or any(data.iterdir()):
    raise SystemExit('Expected an empty temporary fixture.')
os.environ['NEWSRS_DATA_DIR'] = str(data)
sys.path.insert(0, str(root/'backend'))
from newsrs.migrate import upgrade_database
from newsrs.local_access import AccessControl
from newsrs.local_ui import mount_web
from newsrs.main import app
import uvicorn

database = data/'newsrs.sqlite3'; upgrade_database(database)
control = AccessControl(b'synthetic', b'synthetic', database=database)
first, _ = control.issue(0); _, target = control.issue(0)
app.state.access_control = control
app.state.access_origin = 'http://newsrs.localhost:18765'
mount_web(app, (root/'frontend/dist').resolve(strict=True))
listener = socket.socket(); listener.bind(('127.0.0.1',0)); listener.listen(128)
fd = os.open(data/'fixture.json', os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as output:
    json.dump({'port':listener.getsockname()[1], 'cookie':first, 'target':target}, output)
print('ready', flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
