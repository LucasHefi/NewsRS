"""Run a disposable server with two texts and synthetic queue history."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected an empty disposable test directory.')
data = Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-job-handoff-') or any(data.iterdir()):
    raise SystemExit('Expected an empty disposable test directory.')
sys.path[:0] = [str(root / 'backend'), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.job_queue import JobSpec
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn

patch = MonkeyPatch()
_, engine, queue, spec, client, _, article, _, lyric = fixture_queue(data, patch)
try:
    old, _ = queue.enqueue('old-version', spec)
    queue.cancel(old.id)
    edited = client.post(f"/api/v1/lyrics/{lyric['id']}/revisions", json={
        'expected_revision_id': lyric['current']['id'], 'title': 'Nové znění', 'body': 'Nová sloka'}).json()
    approved = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id': edited['current']['id']}).json()
    selected_spec = JobSpec(approved['current']['id'], 'yue2', 'yue2-3b-q8_0', 10, 42)
    selected, _ = queue.enqueue('current-version', selected_spec)
    other = client.post('/api/v1/lyrics', json={'article_id': article['id'], 'article_revision_id': article['current_revision_id'],
        'title': 'Jiný text', 'body': 'Jiná sloka'}).json()
    other = client.post(f"/api/v1/lyrics/{other['id']}/approval", json={'expected_revision_id': other['current']['id']}).json()
    other_spec = JobSpec(other['current']['id'], 'yue2', 'yue2-3b-q8_0', 10, 42)
    for index in range(25):
        item, _ = queue.enqueue(f'other-history-{index}', other_spec)
        queue.cancel(item.id)
    different, _ = queue.enqueue('other-queued', other_spec)
    listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
    origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin = origin; mount_web(app, root / 'frontend/dist')
    print(json.dumps({'origin': origin, 'selected': selected.id, 'old': old.id, 'other': different.id}), flush=True)
    uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally:
    client.close(); engine.dispose(); patch.undo()
