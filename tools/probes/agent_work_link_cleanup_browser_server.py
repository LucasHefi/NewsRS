"""Serve a synthetic work-link request from disposable data only."""
import json,os,socket,sys,tempfile
from pathlib import Path
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-work-link-browser-') or any(data.iterdir()):raise SystemExit('Expected empty temporary directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_playlist import make_track
from sqlalchemy.orm import Session
from newsrs import agent_work_link_cleanup as core, agent_music_work_links as links
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,queue,spec,_,*_=fixture_queue(data,patch)
track=make_track(data,queue,spec,'synthetic-work-link');final=data/'music-artifacts'/f'{track}.wav';final.chmod(0o600)
work=final.with_name(f'.{track}.{uuid4()}.partial');os.link(final,work)
with Session(engine) as session:candidate=links.candidates(session).items[0]
proposal=core.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=track,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=0)
with Session(engine) as session:core.submit(proposal,session)
listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
print(json.dumps({'url':origin,'request_id':proposal.request_id,'job_id':track}),flush=True)
try:uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:engine.dispose();patch.undo()
