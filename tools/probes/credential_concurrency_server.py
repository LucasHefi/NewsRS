"""Disposable loopback server for the two-tab credential concurrency probe."""
from pathlib import Path
import os
import socket
import sys
import tempfile
import threading

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Explicit disposable test data required.')
data = Path(sys.argv[2]).resolve(strict=True)
if (data.parent != Path(tempfile.gettempdir()).resolve() or not data.name.startswith('newsrs-credentials-race-')
        or not data.is_dir() or any(data.iterdir())):
    raise SystemExit('Expected an empty disposable test directory.')
os.environ['NEWSRS_DATA_DIR'] = str(data)
sys.path.insert(0, str(root / 'backend'))
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from newsrs.credential_store import CredentialStore
import newsrs.provider_credentials as credentials
import uvicorn

entered = threading.Event()
release = threading.Event()
completed = threading.Event()
values = {}

class SyntheticKeyring:
    def get_password(self, service, username): return values.get((service, username))
    def set_password(self, service, username, value):
        if service.endswith('.openai'):
            entered.set()
            if not release.wait(30): raise RuntimeError('Test did not release keyring')
        values[(service, username)] = value
        if service.endswith('.openai'): completed.set()
    def delete_password(self, service, username): del values[(service, username)]

credentials.CredentialStore.system = lambda: CredentialStore(SyntheticKeyring())
upgrade_database(data / 'newsrs.sqlite3')

@app.get('/__test/credential-state')
def state(): return {'entered': entered.is_set(), 'completed': completed.is_set(),
                     'busy': credentials._provider_locks['openai'].locked()}

@app.post('/__test/release-credential')
def unblock():
    release.set()
    return {'released': True}

listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin
mount_web(app, root / 'frontend/dist')
print(origin, flush=True)
try:
    uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally:
    release.set()
