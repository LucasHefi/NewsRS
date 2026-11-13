"""Disposable OBS VST2 review fixture with a simulated OBS server."""
import json,socket,sys,tempfile,threading,time
from pathlib import Path
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-vst-review-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_obs_vst import FakeVstObs
from test_agent_obs_vst_control import setup,proposal,READ,WRITE
from test_agent_obs_vst_dialog import dialog,DIALOG
from test_agent_audio_api import auth
from newsrs.main import app
from newsrs.agent_audio_api import app as agent_app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch()
with FakeVstObs() as obs:
 api,ui=setup(data,patch,obs)
 try:
  requests=[proposal(api),proposal(api)]
  for item in requests:
   result=api.post('/api/v1/obs/vst/requests',headers=auth(WRITE),json=item)
   assert result.status_code==200 and result.json()['status']=='pending',result.text
  patch.setenv('NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN',DIALOG)
  dialog_item=dialog()
  result=api.post('/api/v1/obs/vst/dialog-requests',headers=auth(DIALOG),json=dialog_item)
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
  print(json.dumps({'origin':origin,'agent':f'http://127.0.0.1:{agent_socket.getsockname()[1]}','first':requests[0]['request_id'],'second':requests[1]['request_id'],'dialog':dialog_item['request_id'],'write':WRITE,'dialog_token':DIALOG}),flush=True)
  uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
 finally:
  agent_server.should_exit=True;thread.join(timeout=10);api.close();ui.close();patch.undo()
