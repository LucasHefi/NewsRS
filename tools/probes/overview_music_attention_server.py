"""Disposable queue fixture for overview-to-music navigation."""
import json,socket,sys,tempfile
from datetime import datetime,timedelta,timezone
from pathlib import Path
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-attention-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_job_queue import fixture_queue
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,queue,spec,client,*_=fixture_queue(data,patch)
try:
 ids={name:queue.enqueue(str(uuid4()),spec)[0].id for name in ('failed','interrupted','old','queued','queued_second')}
 with Session(engine) as session:
  for name,state in [('failed','failed'),('interrupted','interrupted'),('old','failed')]:
   stamp=(datetime.now(timezone.utc)-(timedelta(hours=25) if name=='old' else timedelta())).isoformat(timespec='microseconds').replace('+00:00','Z')
   session.execute(text('UPDATE generation_jobs SET status=:state,updated_at=:stamp WHERE id=:id'),{'state':state,'stamp':stamp,'id':ids[name]})
  session.commit()
 @app.post('/__test/clear-attention')
 def clear_attention():
  stamp=(datetime.now(timezone.utc)-timedelta(hours=25)).isoformat(timespec='microseconds').replace('+00:00','Z')
  with Session(engine) as session:
   session.execute(text("UPDATE generation_jobs SET updated_at=:stamp WHERE status IN ('failed','interrupted')"),{'stamp':stamp});session.commit()
  return {'ok':True}
 @app.post('/__test/start-queued')
 def start_queued():
  lease=queue.claim(lease_seconds=120)
  if lease is None:raise RuntimeError('No synthetic queued job')
  return {'job_id':lease.job.id}
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
 origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'origin':origin,'ids':ids}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:client.close();engine.dispose();patch.undo()
