"""Disposable backend with one old queued job and newer cancelled history."""
from pathlib import Path
import json, os, socket, sys
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory.')
data=Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an absolute, existing and empty test directory.')
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
sys.path[:0]=[str(backend),str(root/'backend/tests')]
import newsrs
if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web/'index.html').is_file():
    raise SystemExit('Expected backend or web build is unavailable.')
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.job_queue import JobSpec
from newsrs.agent_tracks import TrackDecisionInput, decide as decide_track
from sqlalchemy.orm import Session
import hashlib
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch()
database,engine,queue,spec,client,_,article,*_=fixture_queue(data,patch)
for index in range(105):
    draft=client.post('/api/v1/lyrics',json={'article_id':article['id'],'article_revision_id':article['current_revision_id'],
        'title':f'Nový návrh {index}','body':'Testovací sloka'})
    if draft.status_code!=201:raise RuntimeError('Synthetic draft creation failed.')
spec=JobSpec(spec.lyric_revision_id,'yue2','yue2-3b-q8_0',45,42)
track=make_track(data,queue,spec,'agent-review-ui')
digest=hashlib.sha256((data/'music-artifacts'/f'{track}.wav').read_bytes()).hexdigest()
job,_=queue.enqueue('waiting-oldest',spec,agent=True)
for _ in range(25):
    recent,_=queue.enqueue(str(uuid4()),spec)
    queue.cancel(recent.id)
agent_cancelled,_=queue.enqueue('agent-cancelled',spec,agent=True)
queue.cancel_agent(agent_cancelled.id,1,'queued')
with Session(engine) as session:
    decide_track(track,TrackDecisionInput(decision='approved',expected_sequence=0,expected_sha256=digest),session)
listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin=origin;mount_web(app,web)
print(json.dumps({'origin':origin,'job_id':job.id}),flush=True)
try:uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:engine.dispose();patch.undo()
