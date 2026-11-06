"""Prepare a disposable, silent playlist for real browser player tests."""
import hashlib,json,os,socket,sys,tempfile,wave
from pathlib import Path
root=Path(__file__).resolve().parents[2]
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
if len(sys.argv)!=3 or sys.argv[1] not in ('--disposable-test-data','--seed-only'):raise SystemExit('Expected a disposable data directory.')
seed=sys.argv[1]=='--seed-only';data=Path(sys.argv[2]).resolve(strict=True)
valid=(data.parent.name.startswith('newsrs-flatpak-bundle-') and data.name=='newsrs-data') if seed else data.name.startswith('newsrs-overview-player-')
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not valid or not data.is_dir() or any(data.iterdir()):raise SystemExit('Expected an empty temporary fixture.')
sys.path[:0]=[str(backend),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.main import app
from newsrs.local_ui import mount_web
import newsrs,uvicorn
if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web/'index.html').is_file():raise SystemExit('Test backend or UI unavailable.')
patch=MonkeyPatch();_,engine,queue,spec,client,_,_,_,_=fixture_queue(data,patch)
try:
 job,_=queue.enqueue('overview-synthetic-silence',spec);lease=queue.claim();folder=data/'music-artifacts';folder.mkdir(mode=0o700,exist_ok=True)
 audio=folder/f'{job.id}.wav';frames=48000*20
 with wave.open(str(audio),'wb') as out:
  out.setnchannels(2);out.setsampwidth(2);out.setframerate(48000);out.writeframes(b'\0\0\0\0'*frames)
 raw=audio.read_bytes();queue.finish_artifact(job.id,lease.token,hashlib.sha256(raw).hexdigest(),{'bytes':len(raw),'frames':frames,'sample_rate':48000,'channels':2,'sample_width':2})
 if client.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'approved','expected_sequence':0}).status_code!=201:raise RuntimeError('Test approval failed.')
 added=client.post('/api/v1/playlist/entries',json={'artifact_id':job.id,'expected_revision':0})
 if added.status_code!=201:raise RuntimeError('Test playlist creation failed.')
 if seed:print(json.dumps({'track_id':job.id}),flush=True)
 else:
  @app.post('/__test/artifact-directory/{accessible}')
  def set_artifact_directory_access(accessible:bool):
   folder.chmod(0o700 if accessible else 0o755)
   return {'accessible':accessible}
  listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
  origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,web)
  print(json.dumps({'url':origin,'track_id':job.id}),flush=True)
  uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:
 if 'folder' in locals() and folder.exists():folder.chmod(0o700)
 client.close();engine.dispose();patch.undo()
