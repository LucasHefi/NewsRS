"""Disposable RSS attention fixture; no network requests to RSS servers."""
import json, socket, sys, tempfile
from pathlib import Path
root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data': raise SystemExit('Expected disposable data')
data = Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-feed-attention-') or any(data.iterdir()): raise SystemExit('Expected empty disposable directory')
sys.path[:0] = [str(root/'backend'), str(root/'backend/tests')]
from pytest import MonkeyPatch
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_feed_attention import setup_data
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch = MonkeyPatch(); engine, client, _, ids = setup_data(data, patch)
try:
 @app.post('/__test/clear-attention')
 def clear_attention():
  with Session(engine) as session:
   session.execute(text('UPDATE feeds SET last_refresh_error=NULL'))
   session.execute(text("UPDATE feed_conflict_records SET ignored_at='2026-01-01T00:00:00Z' WHERE ignored_at IS NULL")); session.commit()
  return {'ok': True}
 @app.post('/__test/set-error')
 def set_error():
  with Session(engine) as session:
   session.execute(text("UPDATE feeds SET last_refresh_error='synthetic' WHERE id=:id"), {'id': ids['error']}); session.commit()
  return {'ok': True}
 listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
 origin = f'http://127.0.0.1:{listener.getsockname()[1]}'; app.state.desktop_origin = origin; mount_web(app, root/'frontend/dist')
 print(json.dumps({'origin': origin, 'ids': ids}), flush=True)
 uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally: client.close(); engine.dispose(); patch.undo()
