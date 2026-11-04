"""Serve the actual UI and synthetic OBS using disposable data only."""
import json, os, socket, sys, tempfile
from pathlib import Path
root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] not in ('--disposable-test-data', '--flatpak-test-data'): raise SystemExit('Disposable fixture required')
data = Path(sys.argv[2]).resolve(strict=True)
valid = (data.name == 'newsrs-data' and data.parent.name.startswith('newsrs-flatpak-bundle-')) if sys.argv[1] == '--flatpak-test-data' else data.name.startswith('newsrs-obs-canvas-')
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not valid or any(data.iterdir()): raise SystemExit('Empty temporary fixture required')
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
sys.path[:0] = [str(backend),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_obs_scene import fixture_playlist_scene
from test_obs_scene_control import SceneControlObs
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch(); client, _, _=fixture_playlist_scene(data,patch)
try:
    with SceneControlObs() as obs:
        obs.visual_size=(640,480);obs.canvas=(640,360)
        @app.get('/__test/scene-changes')
        def scene_changes():
            return {'count':obs.requests.count('SetCurrentProgramScene'),'resizes':obs.requests.count('SetInputSettings'),'size':obs.visual_size,'fits':obs.requests.count('SetSceneItemTransform')}
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
        origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
        app.state.desktop_origin=origin;mount_web(app,web)
        print(json.dumps({'origin':origin,'port':obs.port,'scene':obs.scene,'audio':obs.audio}),flush=True)
        uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:
    client.close();patch.undo()
