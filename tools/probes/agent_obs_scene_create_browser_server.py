"""Disposable scene-creation UI fixture backed by a synthetic OBS server."""
import json, socket, sys, tempfile, threading, time
from pathlib import Path

root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data': raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-scene-create-') or any(data.iterdir()): raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_obs_scene import SceneObs, fixture
from test_agent_obs_scene_create_prepare import configure, proposal
from test_agent_audio_api import auth, client
from newsrs.main import app
from newsrs.agent_audio_api import app as agent_app
from newsrs.local_ui import mount_web
import uvicorn

patch=MonkeyPatch()
with SceneObs() as obs:
 ui,scene=fixture(data,patch);configure(patch,obs);write='W'*43;read='R'*43
 patch.setenv('NEWSRS_AGENT_OBS_SCENE_CREATE_WRITE_TOKEN',write);patch.setenv('NEWSRS_AGENT_OBS_SCENE_CREATE_READ_TOKEN',read)
 api=client();item=proposal(scene).model_dump()
 result=api.post('/api/v1/obs-scene-creation/requests',headers=auth(write),json=item)
 assert result.status_code==200 and result.json()['status']=='pending',result.text
 agent_socket=socket.socket();agent_socket.bind(('127.0.0.1',0));agent_socket.listen(128)
 agent_server=uvicorn.Server(uvicorn.Config(agent_app,log_level='warning',proxy_headers=False,access_log=False))
 thread=threading.Thread(target=lambda:agent_server.run(sockets=[agent_socket]),daemon=True);thread.start()
 for _ in range(100):
  if agent_server.started:break
  time.sleep(.05)
 else:raise RuntimeError('Agent fixture did not start')
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
 origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'origin':origin,'agent':f'http://127.0.0.1:{agent_socket.getsockname()[1]}','request':item['request_id'],'write':write}),flush=True)
 try:uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
 finally:
  agent_server.should_exit=True;thread.join(timeout=10);api.close();ui.close();patch.undo()
