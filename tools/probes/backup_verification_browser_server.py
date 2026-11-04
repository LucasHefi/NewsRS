"""Serve only synthetic local backups in an empty disposable directory."""
import json, os, socket, sys, tempfile
from pathlib import Path
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
if len(sys.argv)!=3 or sys.argv[1] not in ('--disposable-test-data','--seed-only'):raise SystemExit('Disposable fixture required')
seed=sys.argv[1]=='--seed-only'
data=Path(sys.argv[2]).resolve(strict=True)
valid=(data.name=='newsrs-data' and data.parent.name.startswith('newsrs-flatpak-bundle-')) if seed else data.name.startswith('newsrs-backup-check-')
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not valid or any(data.iterdir()):raise SystemExit('Empty temporary fixture required')
sys.path[:0]=[str(backend),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.backup_bundle import create_backup
from newsrs import backup_verify_cleanup as cleanup
from newsrs.main import app
from newsrs.local_ui import mount_web
import newsrs,uvicorn
if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web/'index.html').is_file():raise SystemExit('Invalid backend or UI')
patch=MonkeyPatch();_,engine,queue,spec,client,*_=fixture_queue(data,patch)
try:
    make_track(data,queue,spec,'verification-browser')
    folder=data/'backups';folder.mkdir(mode=0o700)
    good,bad=str(uuid4()),str(uuid4())
    create_backup(data,folder/f'{good}.zip')
    corrupt=folder/f'{bad}.zip';corrupt.write_bytes(b'synthetic broken zip');corrupt.chmod(0o600)
    leftover=folder/'.newsrs-verify-12345678';leftover.mkdir(mode=0o700);cleanup.mark(leftover,'a'*32)
    payload=leftover/'synthetic';payload.write_bytes(b'disposable data');payload.chmod(0o600)
    (folder/'.newsrs-verify-abcdefgh').mkdir(mode=0o700)
    if seed:print(json.dumps({'good':good,'bad':bad}),flush=True)
    else:
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
        origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
        app.state.desktop_origin=origin;mount_web(app,web)
        print(json.dumps({'origin':origin,'good':good,'bad':bad}),flush=True)
        uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:
    client.close();engine.dispose();patch.undo()
