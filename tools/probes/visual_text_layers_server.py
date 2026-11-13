"""Serve only disposable synthetic data for visual_text_layers_browser.cjs."""
from pathlib import Path
import base64
import os
import socket
import sqlite3
import sys

root = Path(__file__).resolve().parents[2]
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(root / 'backend'))).resolve(strict=True)
web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', str(root / 'frontend/dist'))).resolve(strict=True)
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory.')
data = Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an absolute, existing and empty test directory.')
os.environ['NEWSRS_DATA_DIR'] = str(data)
sys.path.insert(0, str(backend))
import newsrs
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from fastapi.testclient import TestClient
import uvicorn

if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web / 'index.html').is_file():
    raise SystemExit('Expected backend or web build is unavailable.')
upgrade_database(data / 'newsrs.sqlite3')
png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQaPgAAAIkAYFvkeRkAAAAAElFTkSuQmCC')
response = TestClient(app).post('/api/v1/visual/assets', content=png, headers={'X-NewsRS-Title': 'Testovaci-logo'})
assert response.status_code == 201
if os.environ.get('NEWSRS_TEST_SCENE_MANY') == '1':
    original = TestClient(app).post('/api/v1/visual/scenes', json={'name':'Dlouhá historie',
        'text_layers':[{'content':'Text první verze'}]}).json()
    with sqlite3.connect(data / 'newsrs.sqlite3') as db:
        db.executemany('INSERT INTO visual_scene_revisions(scene_id,sequence,name,created_at,transition) VALUES (?,?,?,?,?)',
                       [(original['id'], number, 'Dlouhá historie', original['created_at'], 'cut') for number in range(2, 206)])
        db.execute('UPDATE visual_scenes SET current_revision=205 WHERE id=?', (original['id'],))
if os.environ.get('NEWSRS_TEST_SCENE_AGENT_ORIGIN') == '1':
    from uuid import uuid4
    from newsrs.agent_audio_api import app as agent_app
    token = 'x' * 43
    os.environ['NEWSRS_AGENT_SCENES_WRITE_TOKEN'] = token
    scene_id = str(uuid4())
    assert TestClient(app).put('/api/v1/agent-scene-library/settings', json={'mode':'direct','expected_revision':0}).status_code == 200
    agent = TestClient(agent_app, base_url='http://127.0.0.1', client=('127.0.0.1', 1234))
    created = agent.post('/api/v1/scenes/' + scene_id, headers={'Authorization': 'Bearer ' + token},
                         json={'name':'Agentní test', 'items':[], 'overlays':[], 'text_layers':[], 'transition':'cut', 'confirmed':True})
    assert created.status_code == 201
    changed = TestClient(app).put('/api/v1/visual/scenes/' + scene_id, json={'name':'Agentní test', 'items':[],
                                  'overlays':[], 'text_layers':[{'content':'Novější text'}], 'transition':'cut', 'expected_revision':1})
    assert changed.status_code == 200
listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin; mount_web(app, web)
print(origin, flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
