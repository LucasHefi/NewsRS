#!/usr/bin/env python3
"""Exercise only a just-built installer on a disposable hosted Windows runner."""
from contextlib import closing
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import signal
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
from uuid import uuid4
import zipfile

from windows_ui_smoke import BASE, Browser, app_ready, open_model_settings, open_settings_area, request, stop, wait_for


def wait_listener_closed():
    def closed():
        with closing(socket.socket()) as probe:
            probe.settimeout(.25)
            return probe.connect_ex(('127.0.0.1',18765)) != 0
    wait_for(closed, timeout=15)


def read_schema_when_available(path):
    attempts = 0
    def read():
        nonlocal attempts
        attempts += 1
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=rw', uri=True, timeout=2)) as database:
                return (database.execute('SELECT version_num FROM alembic_version').fetchone()[0], attempts)
        except sqlite3.OperationalError:
            return None
    return wait_for(read, timeout=15)


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 2):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    installer = Path(sys.argv[1]).resolve(strict=True)
    if not installer.is_relative_to(runner) or installer.name != 'NewsRS-prototype-setup.exe':
        raise SystemExit('Expected the newly built test installer below RUNNER_TEMP.')
    installer_hash = hashlib.sha256(installer.read_bytes()).hexdigest()
    # Console control events target only our new child process group. Hosted
    # runners may start without a console, so allocate one for this test.
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    if not kernel32.AllocConsole() and ctypes.get_last_error() != 5:
        raise ctypes.WinError(ctypes.get_last_error())
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-installer-', dir=runner) as temporary:
        root = Path(temporary).resolve(); installed = root / 'installed'; data = root / 'Data česká' / 'NewsRS-prototype'
        env = os.environ.copy(); env.pop('NEWSRS_DATA_DIR', None)
        env.update({'LOCALAPPDATA': str(data.parent), 'PYTHONUTF8':'1',
            'PYTHONHOME': str(root/'nonexistent-python'), 'PYTHONPATH': str(root/'untrusted-pythonpath')})
        data.parent.mkdir()
        subprocess.run([str(installer), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/DIR='+str(installed)],
                       env=env, stdin=subprocess.DEVNULL, check=True, timeout=180)
        python = installed / 'runtime' / 'python.exe'; launcher = installed / 'launch.py'; shortcut = installed / 'NewsRS.cmd'
        if not all(path.is_file() for path in (python, launcher, shortcut, installed/'app'/'web'/'index.html')):
            raise RuntimeError('Installed files missing.')
        failure_dir = root/'failed-first-start'; failure_dir.mkdir()
        failure_check = '''
import importlib.util, pathlib, sys
root, target = map(pathlib.Path, sys.argv[1:])
sys.path.insert(0, str(root / 'app' / 'backend'))
spec = importlib.util.spec_from_file_location('installed_launcher', root / 'launch.py')
launcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(launcher)
import newsrs.migrate
from newsrs.local_ui_error import LocalUIError
original_upgrade = newsrs.migrate.upgrade_database
def fail(candidate):
    candidate.write_bytes(b'partial')
    raise RuntimeError('simulated first-start failure')
newsrs.migrate.upgrade_database = fail
try:
    launcher.initialize_database(target)
except LocalUIError:
    pass
else:
    raise RuntimeError('Failure was not reported')
if list(target.parent.iterdir()):
    raise RuntimeError('Failed first start left database files')
newsrs.migrate.upgrade_database = original_upgrade
launcher.initialize_database(target)
from newsrs.local_ui import check_database
check_database(target)
'''
        subprocess.run([str(python), '-I', '-X', 'utf8', '-c', failure_check,
                        str(installed), str(failure_dir/'newsrs.sqlite3')],
                       env=env, stdin=subprocess.DEVNULL, check=True, timeout=30)
        backup_primitives = '''
import hashlib, io, json, os, pathlib, sqlite3, subprocess, sys, zipfile
from contextlib import closing
installed, root, probes = map(pathlib.Path, sys.argv[1:])
sys.path.insert(0, str(installed / 'app' / 'backend'))
sys.path.insert(0, str(probes))
from newsrs.backup_bundle import BackupError, _create_backup_impl, _read_archive_file, _rename_noreplace, _require_space, _restore_backup_impl, _restore_input, create_backup, restore_backup
from newsrs.windows_files import _current_user_sid, create_private_directory, hold_directory, hold_directory_tree, require_private_directory_acl
root.mkdir()
_require_space(root, 0)
try:
    _require_space(root, 2**63)
except BackupError:
    pass
else:
    raise RuntimeError('Impossible disk-space request was accepted')
for kind in ('file', 'directory'):
    source = root / ('source-' + kind); source.mkdir()
    (source / 'source.txt').write_text('source')
    target = root / ('target-' + kind)
    if kind == 'file': target.write_text('original')
    else:
        target.mkdir(); (target / 'original.txt').write_text('original')
    try:
        _rename_noreplace(source, target)
    except BackupError:
        pass
    else:
        raise RuntimeError('An existing destination was replaced')
    original = target if kind == 'file' else target / 'original.txt'
    if original.read_text() != 'original' or (source / 'source.txt').read_text() != 'source':
        raise RuntimeError('Collision changed existing files')
source = root / 'source-new'; source.mkdir(); (source / 'item.txt').write_text('restored')
target = root / 'obnovena data'; _rename_noreplace(source, target)
if source.exists() or (target / 'item.txt').read_text() != 'restored':
    raise RuntimeError('New destination was not published')
content = b'synthetic archive content'
digest = hashlib.sha256(content).hexdigest()
memory = io.BytesIO()
with zipfile.ZipFile(memory, 'w') as archive: archive.writestr('item', content)
with zipfile.ZipFile(memory) as archive:
    extracted = root / 'archive-item'
    _read_archive_file(archive, 'item', extracted, len(content), digest)
    if extracted.read_bytes() != content: raise RuntimeError('Extracted content differs')
    existing = root / 'existing-item'; existing.write_bytes(b'original')
    linked = root / 'linked-item'; os.link(existing, linked)
    for occupied in (existing, linked, root):
        try: _read_archive_file(archive, 'item', occupied, len(content), digest)
        except OSError: pass
        else: raise RuntimeError('An existing destination was overwritten')
    if existing.read_bytes() != b'original': raise RuntimeError('Existing data changed')
    symlink = root / 'symlink-item'; symlink_checked = False
    try: symlink.symlink_to(existing)
    except OSError: pass
    else:
        try: _read_archive_file(archive, 'item', symlink, len(content), digest)
        except OSError: symlink_checked = True
        else: raise RuntimeError('Symbolic link destination was accepted')
        if existing.read_bytes() != b'original': raise RuntimeError('Link target changed')
    guarded = root / 'guarded-parent'; guarded.mkdir()
    moved = root / 'renamed-parent'
    with hold_directory(guarded):
        try: guarded.rename(moved)
        except OSError: pass
        else: raise RuntimeError('Held destination directory was renamed')
        _read_archive_file(archive, 'item', guarded / 'inside', len(content), digest)
    guarded.rename(moved)
    if (moved / 'inside').read_bytes() != content: raise RuntimeError('Guarded extraction differs')
    directory_link = root / 'directory-link'; directory_link_checked = False
    try: directory_link.symlink_to(moved, target_is_directory=True)
    except OSError: pass
    else:
        try: _read_archive_file(archive, 'item', directory_link / 'unexpected', len(content), digest)
        except OSError: directory_link_checked = True
        else: raise RuntimeError('Reparse-point parent was accepted')
        if (moved / 'unexpected').exists(): raise RuntimeError('Link target was modified')
    tree = root / 'tree'; tree.mkdir()
    middle = tree / 'middle'; middle.mkdir()
    leaf = middle / 'leaf'; leaf.mkdir()
    with hold_directory_tree(tree, leaf):
        for folder in (tree, middle, leaf):
            try: folder.rename(folder.with_name(folder.name + '-moved'))
            except OSError: pass
            else: raise RuntimeError('Held tree directory was renamed')
        attempt = subprocess.run([sys.executable, '-I', '-c',
            'import pathlib,sys; pathlib.Path(sys.argv[1]).rename(sys.argv[2])',
            str(middle), str(tree/'other-process-move')], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        if attempt.returncode == 0 or not middle.is_dir():
            raise RuntimeError('Another process renamed the held directory')
        _read_archive_file(archive, 'item', leaf / 'inside', len(content), digest, guard_root=tree)
    if (leaf / 'inside').read_bytes() != content: raise RuntimeError('Tree extraction differs')
    middle.rename(tree/'middle-moved')
    if not (tree/'middle-moved'/'leaf'/'inside').is_file(): raise RuntimeError('Tree could not be released')
    outside = root / 'outside'; outside.mkdir(); (outside/'leaf').mkdir()
    ancestor_link = tree / 'link'; ancestor_link_checked = False
    try: ancestor_link.symlink_to(outside, target_is_directory=True)
    except OSError: pass
    else:
        try: _read_archive_file(archive, 'item', ancestor_link/'leaf'/'unexpected', len(content), digest, guard_root=tree)
        except OSError: ancestor_link_checked = True
        else: raise RuntimeError('Reparse point inside guarded tree was accepted')
        if (outside/'leaf'/'unexpected').exists(): raise RuntimeError('Link target was modified')
archive_file = root/'input.zip'; archive_file.write_bytes(memory.getvalue())
with open(archive_file, 'ab'):
    try:
        with _restore_input(archive_file, None): pass
    except OSError: pass
    else: raise RuntimeError('Archive with an existing writer was accepted')
with _restore_input(archive_file, None) as input_file:
    with zipfile.ZipFile(input_file) as archive:
        if archive.read('item') != content: raise RuntimeError('Archive contents differ')
    operations = [
        "import pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(b'changed')",
        "import pathlib,sys; pathlib.Path(sys.argv[1]).rename(sys.argv[2])",
    ]
    for operation in operations:
        attempt = subprocess.run([sys.executable, '-I', '-c', operation, str(archive_file), str(root/'moved.zip')],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        if attempt.returncode == 0: raise RuntimeError('Another process changed an open archive')
if archive_file.read_bytes() != memory.getvalue(): raise RuntimeError('Archive changed during the read')
hardlink = root/'input-hardlink.zip'; os.link(archive_file, hardlink)
try:
    with _restore_input(archive_file, None): pass
except OSError: pass
else: raise RuntimeError('Hard-linked archive was accepted')
hardlink.unlink()
archive_symlink = root/'input-symlink.zip'; input_symlink_checked = False
try: archive_symlink.symlink_to(archive_file)
except OSError: pass
else:
    try:
        with _restore_input(archive_symlink, None): pass
    except OSError: input_symlink_checked = True
    else: raise RuntimeError('Symbolic-link archive was accepted')
archive_file.rename(root/'moved.zip')
database = root.parent/'failed-first-start'/'newsrs.sqlite3'
from newsrs.db import create_sqlite_engine
from newsrs.models import Feed
from sqlalchemy.orm import Session
engine = create_sqlite_engine(database)
with Session(engine) as session:
    session.add(Feed(title='Fiktivni zdroj pro obnovu', url='https://example.org/restore.xml', enabled=True))
    session.commit()
engine.dispose()
from synthetic_restore_fixture import populate
fixture = populate(database.parent)
from fastapi.testclient import TestClient
from newsrs.main import app
with TestClient(app) as music_client:
    audio_url = f"/api/v1/tracks/{fixture['audio_id']}/audio"
    audio_response = music_client.get(audio_url)
    if audio_response.status_code != 200 or audio_response.content != fixture['audio']:
        raise RuntimeError('Windows track audio did not match')
    partial = music_client.get(audio_url, headers={'Range': 'bytes=1-7'})
    if partial.status_code != 206 or partial.content != fixture['audio'][1:8]:
        raise RuntimeError('Windows track audio range did not match')
    decision = music_client.post(f"/api/v1/tracks/{fixture['audio_id']}/decisions",
                                 json={'decision': 'approved', 'expected_sequence': 0})
    if decision.status_code != 201: raise RuntimeError(f'Windows track approval failed: {decision.status_code}')
    added = music_client.post('/api/v1/playlist/entries', json={'artifact_id': fixture['audio_id'], 'expected_revision': 0})
    if added.status_code != 201: raise RuntimeError(f'Windows playlist add failed: {added.status_code}')
    entry = added.json()['entries'][0]['id']
    played = music_client.get(f'/api/v1/playlist/entries/{entry}/audio')
    if played.status_code != 200 or played.content != fixture['audio']:
        raise RuntimeError('Windows playlist audio did not match')
    audio_path = database.parent/'music-artifacts'/f"{fixture['audio_id']}.wav"
    link = audio_path.with_name('unsafe-test-link.wav'); os.link(audio_path, link)
    try:
        if music_client.get(audio_url).status_code != 409: raise RuntimeError('Hard-linked track was accepted')
    finally: link.unlink()
    audio_path.write_bytes(fixture['audio'][:-1] + bytes([fixture['audio'][-1] ^ 1]))
    try:
        if music_client.get(audio_url).status_code != 409: raise RuntimeError('Altered track was accepted')
    finally: audio_path.write_bytes(fixture['audio'])
from newsrs.visual_media import _open_windows_asset
visual = database.parent/'visual-assets'/f"{fixture['image_id']}.bin"
visual_row = {'id': fixture['image_id'], 'size_bytes': len(fixture['image']),
              'sha256': hashlib.sha256(fixture['image']).hexdigest()}
visual_fd = _open_windows_asset(visual_row)
try:
    if os.read(visual_fd, len(fixture['image']) + 1) != fixture['image']:
        raise RuntimeError('Internal Windows visual read differs')
    attempt = subprocess.run([sys.executable, '-I', '-c',
        "import pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(b'changed')", str(visual)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    if attempt.returncode == 0: raise RuntimeError('An open visual file was modified')
finally:
    os.close(visual_fd)
visual_link = visual.with_name('extra-test-link.bin'); os.link(visual, visual_link)
try:
    try: _open_windows_asset(visual_row)
    except OSError: pass
    else: raise RuntimeError('Hard-linked visual file was accepted')
finally: visual_link.unlink()
visual.write_bytes(fixture['image'][:-1] + bytes([fixture['image'][-1] ^ 1]))
try:
    try: _open_windows_asset(visual_row)
    except OSError: pass
    else: raise RuntimeError('Modified visual file was accepted')
finally: visual.write_bytes(fixture['image'])
import asyncio
from starlette.requests import Request
from fastapi import HTTPException
from newsrs.visual_media import _import_windows_asset
def upload_request(payload):
    sent = False
    async def receive():
        nonlocal sent
        if sent: return {'type': 'http.disconnect'}
        sent = True
        return {'type': 'http.request', 'body': payload, 'more_body': False}
    return Request({'type': 'http', 'method': 'POST', 'path': '/internal',
        'headers': [(b'content-length', str(len(payload)).encode()), (b'x-newsrs-title', b'Synthetic')]}, receive)
fresh_parent = root/'fresh-parent'; fresh_parent.mkdir()
fresh_root = fresh_parent/'fresh-media-data'; fresh_root.mkdir()
from newsrs.migrate import upgrade_database
upgrade_database(fresh_root/'newsrs.sqlite3')
original_data_dir = os.environ['NEWSRS_DATA_DIR']; os.environ['NEWSRS_DATA_DIR'] = str(fresh_root)
fresh_engine = create_sqlite_engine(fresh_root/'newsrs.sqlite3')
try:
    with Session(fresh_engine) as session:
        first = asyncio.run(_import_windows_asset(upload_request(fixture['image']), session))
    require_private_directory_acl(fresh_root/'visual-assets')
    if (fresh_root/'visual-assets'/(first['id']+'.bin')).read_bytes() != fixture['image']:
        raise RuntimeError('Fresh media directory import differs')
    with Session(fresh_engine) as session:
        second = asyncio.run(_import_windows_asset(upload_request(fixture['image']), session))
    if first['id'] == second['id']: raise RuntimeError('Repeated import reused its identifier')
    from newsrs.visual_media import _windows_media_directory
    moved_parent = root/'fresh-parent-moved'
    fresh_engine.dispose()
    with _windows_media_directory(fresh_root):
        attempt = subprocess.run([sys.executable, '-I', '-c',
            "import pathlib,sys; pathlib.Path(sys.argv[1]).rename(sys.argv[2])", str(fresh_parent), str(moved_parent)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        if attempt.returncode == 0: raise RuntimeError('Guarded media ancestor was renamed')
    fresh_parent.rename(moved_parent); moved_parent.rename(fresh_parent)
    fresh_engine = create_sqlite_engine(fresh_root/'newsrs.sqlite3')
    junction = root/'redirected-data'
    subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(junction), str(fresh_root)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=10)
    os.environ['NEWSRS_DATA_DIR'] = str(junction)
    try:
        with Session(fresh_engine) as session:
            try: asyncio.run(_import_windows_asset(upload_request(fixture['image']), session))
            except OSError: pass
            else: raise RuntimeError('Redirected media ancestor was accepted')
    finally:
        os.environ['NEWSRS_DATA_DIR'] = str(fresh_root)
        junction.rmdir()
    from fastapi.testclient import TestClient
    from newsrs.main import app
    import newsrs.visual_media as visual_module
    app.dependency_overrides[visual_module._windows_media_enabled] = lambda: True
    try:
        with TestClient(app) as client:
            if client.get('/api/v1/visual/capabilities').json() != {'media_files_available': True}:
                raise RuntimeError('Test-only capability override failed')
            response = client.post('/api/v1/visual/assets', content=fixture['image'],
                headers={'content-type': 'application/octet-stream', 'x-newsrs-title': 'API test'})
            response.raise_for_status(); api_id = response.json()['id']
            content = client.get(f'/api/v1/visual/assets/{api_id}/content')
            if content.status_code != 200 or content.content != fixture['image']:
                raise RuntimeError('Visual API read differs')
            partial = client.get(f'/api/v1/visual/assets/{api_id}/content', headers={'Range': 'bytes=1-7'})
            if partial.status_code != 206 or partial.content != fixture['image'][1:8]:
                raise RuntimeError('Visual API range differs')
            removed = client.delete(f'/api/v1/visual/assets/{api_id}')
            if removed.status_code != 200 or not removed.json()['file_removed']:
                raise RuntimeError('Visual API deletion failed')
            if client.get(f'/api/v1/visual/assets/{api_id}/content').status_code != 404:
                raise RuntimeError('Deleted visual is still available')
    finally:
        app.dependency_overrides.pop(visual_module._windows_media_enabled, None)
finally:
    fresh_engine.dispose(); os.environ['NEWSRS_DATA_DIR'] = original_data_dir
engine = create_sqlite_engine(database)
before_files = {p.name for p in visual.parent.iterdir()}
with Session(engine) as session:
    try: asyncio.run(_import_windows_asset(upload_request(b'not an image'), session))
    except HTTPException as error:
        if error.status_code != 415: raise
    else: raise RuntimeError('Invalid visual upload was accepted')
if {p.name for p in visual.parent.iterdir()} != before_files:
    raise RuntimeError('Invalid visual upload left a file')
import threading
import newsrs.visual_media as visual_module
started, release = threading.Event(), threading.Event()
original_write = visual_module._write_all
def delayed_write(fd, block):
    started.set()
    if not release.wait(10): raise RuntimeError('Synthetic write timed out')
    original_write(fd, block)
async def cancelled_import(session):
    task = asyncio.create_task(_import_windows_asset(upload_request(fixture['image']), session))
    try:
        if not await asyncio.to_thread(started.wait, 5): raise RuntimeError('Synthetic write did not start')
        task.cancel(); await asyncio.sleep(0); task.cancel(); await asyncio.sleep(.05)
        if task.done(): raise RuntimeError('Import closed its handle while writing')
        release.set()
        try: await task
        except asyncio.CancelledError: pass
        else: raise RuntimeError('Cancelled import completed')
    finally: release.set()
visual_module._write_all = delayed_write
try:
    with Session(engine) as session: asyncio.run(cancelled_import(session))
finally: visual_module._write_all = original_write
if {p.name for p in visual.parent.iterdir()} != before_files:
    raise RuntimeError('Cancelled visual upload left a file')
subprocess.run(['icacls', str(visual.parent), '/grant', '*S-1-1-0:(OI)(CI)(RX)'],
               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15)
try:
    try: _open_windows_asset(visual_row)
    except OSError: pass
    else: raise RuntimeError('Visual read accepted a directory with wider ACL')
    with Session(engine) as session:
        try: asyncio.run(_import_windows_asset(upload_request(fixture['image']), session))
        except OSError: pass
        else: raise RuntimeError('Visual import accepted a directory with wider ACL')
finally:
    subprocess.run(['icacls', str(visual.parent), '/remove:g', '*S-1-1-0'],
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15)
if {p.name for p in visual.parent.iterdir()} != before_files:
    raise RuntimeError('Rejected directory access left a file')
with Session(engine) as session:
    imported = asyncio.run(_import_windows_asset(upload_request(fixture['image']), session))
imported_path = visual.parent / (imported['id'] + '.bin')
if imported_path.read_bytes() != fixture['image'] or imported['media_type'] != 'image/png':
    raise RuntimeError('Imported visual file differs')
with Session(engine) as session:
    from newsrs.models import VisualAsset
    record = session.get(VisualAsset, imported['id'])
    if not record or record.sha256 != hashlib.sha256(fixture['image']).hexdigest():
        raise RuntimeError('Imported visual database record is missing')
from fastapi.testclient import TestClient
from newsrs.main import app
from newsrs.visual_media import _delete_windows_asset
with TestClient(app) as client:
    response = client.post('/api/v1/visual/scenes', json={'name': 'Synthetic scene', 'items': [{'asset_id': fixture['image_id']}]})
    response.raise_for_status()
with Session(engine) as session:
    try: _delete_windows_asset(fixture['image_id'], session)
    except HTTPException as error:
        if error.status_code != 409: raise
    else: raise RuntimeError('Scene-referenced asset was removed')
if not visual.is_file(): raise RuntimeError('Referenced media disappeared')
link = imported_path.with_name('delete-test-link.bin'); os.link(imported_path, link)
try:
    with Session(engine) as session:
        try: _delete_windows_asset(imported['id'], session)
        except HTTPException as error:
            if error.status_code != 409: raise
        else: raise RuntimeError('Hard-linked asset was removed')
finally: link.unlink()
with Session(engine) as session:
    if not session.get(VisualAsset, imported['id']): raise RuntimeError('Unsafe deletion removed record')
with Session(engine) as session:
    result = _delete_windows_asset(imported['id'], session)
    if result != {'id': imported['id'], 'file_removed': True, 'directory_synced': True}:
        raise RuntimeError('Unexpected visual deletion result')
if imported_path.exists(): raise RuntimeError('Deleted visual file remains')
with Session(engine) as session:
    if session.get(VisualAsset, imported['id']): raise RuntimeError('Deleted visual record remains')
engine.dispose()
valid_archive = root/'restore-fixture.zip'
redirect_target = root/'backup-target'; redirect_target.mkdir()
redirect = root/'backup-target-link'
subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(redirect), str(redirect_target)],
               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=10)
try:
    try: _create_backup_impl(database.parent, redirect/'unexpected.zip')
    except BackupError: pass
    else: raise RuntimeError('Backup accepted a redirected destination')
finally: redirect.rmdir()
if list(redirect_target.iterdir()): raise RuntimeError('Redirected destination was changed')
media_folder = database.parent/'music-artifacts'
subprocess.run(['icacls', str(media_folder), '/grant', '*S-1-1-0:(OI)(CI)(RX)'],
               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15)
try:
    try: _create_backup_impl(database.parent, root/'unsafe-media-acl.zip')
    except BackupError: pass
    else: raise RuntimeError('Backup accepted a media directory with wider ACL')
finally:
    subprocess.run(['icacls', str(media_folder), '/remove:g', '*S-1-1-0'],
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15)
if (root/'unsafe-media-acl.zip').exists(): raise RuntimeError('Unsafe media ACL published a backup')
live_archive = root/'live-snapshot.zip'
with sqlite3.connect(database, timeout=5) as writer:
    writer.execute('BEGIN IMMEDIATE')
    writer.execute("UPDATE feeds SET title='Uncommitted synthetic change' WHERE title='Fiktivni zdroj pro obnovu'")
    _create_backup_impl(database.parent, live_archive)
    writer.rollback()
with zipfile.ZipFile(live_archive) as zipped:
    snapshot = root/'live-snapshot.sqlite3'
    snapshot.write_bytes(zipped.read('newsrs.sqlite3'))
with closing(sqlite3.connect(snapshot)) as db:
    if db.execute("SELECT count(*) FROM feeds WHERE title='Fiktivni zdroj pro obnovu'").fetchone()[0] != 1:
        raise RuntimeError('Uncommitted database change leaked into backup')
    if db.execute("SELECT count(*) FROM feeds WHERE title='Uncommitted synthetic change'").fetchone()[0]:
        raise RuntimeError('Backup included uncommitted database change')
snapshot.unlink()
database_link = database.parent/'extra-test-database-link.sqlite3'; os.link(database, database_link)
try:
    try: _create_backup_impl(database.parent, root/'hardlinked-database.zip')
    except BackupError: pass
    else: raise RuntimeError('Backup accepted a hard-linked database')
finally: database_link.unlink()
if (root/'hardlinked-database.zip').exists(): raise RuntimeError('Hard-linked database was published')
summary = _create_backup_impl(database.parent, valid_archive)
if summary['artifacts'] != 1 or summary['visual_assets'] != 1:
    raise RuntimeError('Test backup did not include both media files')
with zipfile.ZipFile(valid_archive) as archive:
    manifest = json.loads(archive.read('manifest.json'))
    db_data = archive.read('newsrs.sqlite3')
    if archive.read('music-artifacts/' + fixture['audio_id'] + '.wav') != fixture['audio']:
        raise RuntimeError('Backup audio differs')
    if archive.read('visual-assets/' + fixture['image_id'] + '.bin') != fixture['image']:
        raise RuntimeError('Backup image differs')
original_archive_digest = hashlib.sha256(valid_archive.read_bytes()).hexdigest()
try: _create_backup_impl(database.parent, valid_archive)
except BackupError: pass
else: raise RuntimeError('Backup accepted an existing archive')
if hashlib.sha256(valid_archive.read_bytes()).hexdigest() != original_archive_digest:
    raise RuntimeError('Backup modified an existing archive')
source_audio = database.parent/'music-artifacts'/f"{fixture['audio_id']}.wav"
extra_link = source_audio.with_name('test-extra-link.wav'); os.link(source_audio, extra_link)
try:
    try: _create_backup_impl(database.parent, root/'linked-media-fixture.zip')
    except BackupError: pass
    else: raise RuntimeError('Backup accepted hard-linked media')
finally:
    extra_link.unlink()
if (root/'linked-media-fixture.zip').exists(): raise RuntimeError('Hard-linked media published an archive')
source_audio.write_bytes(fixture['audio'][:-1] + bytes([fixture['audio'][-1] ^ 1]))
try:
    try: _create_backup_impl(database.parent, root/'changed-media-fixture.zip')
    except BackupError: pass
    else: raise RuntimeError('Backup accepted modified media')
finally:
    source_audio.write_bytes(fixture['audio'])
if (root/'changed-media-fixture.zip').exists(): raise RuntimeError('Modified media published an archive')
destination = root/'restored-test'
result = restore_backup(valid_archive, destination)
if result != {'artifacts': 1, 'visual_assets': 1, 'music_jobs_interrupted': 2, 'lyric_requests_interrupted': 0}:
    raise RuntimeError('Unexpected test restore result')
with sqlite3.connect(destination/'newsrs.sqlite3') as db:
    if db.execute("SELECT count(*) FROM feeds WHERE title='Fiktivni zdroj pro obnovu'").fetchone()[0] != 1:
        raise RuntimeError('Restored database does not contain the test feed')
    statuses = dict(db.execute('SELECT id,status FROM generation_jobs WHERE id IN (?,?)',
                              (fixture['running_id'], fixture['queued_id'])).fetchall())
    if set(statuses.values()) != {'interrupted'} or len(statuses) != 2:
        raise RuntimeError('Unfinished test jobs were not interrupted')
if (destination/'music-artifacts'/f"{fixture['audio_id']}.wav").read_bytes() != fixture['audio']:
    raise RuntimeError('Restored audio differs')
if (destination/'visual-assets'/f"{fixture['image_id']}.bin").read_bytes() != fixture['image']:
    raise RuntimeError('Restored image differs')
require_private_directory_acl(destination/'music-artifacts')
require_private_directory_acl(destination/'visual-assets')
source_dir = os.environ['NEWSRS_DATA_DIR']; os.environ['NEWSRS_DATA_DIR'] = str(destination)
try:
    with TestClient(app) as restored_client:
        restored_audio = restored_client.get(f'/api/v1/playlist/entries/{entry}/audio')
        restored_image = restored_client.get(f"/api/v1/visual/assets/{fixture['image_id']}/content")
        if restored_audio.status_code != 200 or restored_audio.content != fixture['audio']:
            raise RuntimeError('Restored playlist audio was not usable by the application')
        if restored_image.status_code != 200 or restored_image.content != fixture['image']:
            raise RuntimeError('Restored image was not usable by the application')
finally:
    os.environ['NEWSRS_DATA_DIR'] = source_dir
if not valid_archive.is_file() or not database.is_file(): raise RuntimeError('Restore removed its inputs')
if hashlib.sha256(valid_archive.read_bytes()).hexdigest() != original_archive_digest:
    raise RuntimeError('Restore modified the source archive')
if (database.parent/'music-artifacts'/f"{fixture['audio_id']}.wav").read_bytes() != fixture['audio']:
    raise RuntimeError('Restore modified source audio')
if (database.parent/'visual-assets'/f"{fixture['image_id']}.bin").read_bytes() != fixture['image']:
    raise RuntimeError('Restore modified source image')
with sqlite3.connect(database) as db:
    original_statuses = dict(db.execute('SELECT id,status FROM generation_jobs WHERE id IN (?,?)',
                                       (fixture['running_id'], fixture['queued_id'])).fetchall())
    if original_statuses != {fixture['running_id']: 'running', fixture['queued_id']: 'queued'}:
        raise RuntimeError('Restore modified source job states')
try: _restore_backup_impl(valid_archive, destination)
except BackupError: pass
else: raise RuntimeError('Restore accepted an existing destination')
with sqlite3.connect(destination/'newsrs.sqlite3') as db:
    if db.execute("SELECT count(*) FROM feeds WHERE title='Fiktivni zdroj pro obnovu'").fetchone()[0] != 1:
        raise RuntimeError('Restore modified an existing destination')
if (destination/'music-artifacts'/f"{fixture['audio_id']}.wav").read_bytes() != fixture['audio']:
    raise RuntimeError('Restore modified an existing destination audio file')
bad_archive = root/'corrupt-fixture.zip'
with zipfile.ZipFile(bad_archive, 'w', compression=zipfile.ZIP_STORED) as archive:
    archive.writestr('manifest.json', json.dumps(manifest).encode('utf-8'))
    archive.writestr('newsrs.sqlite3', bytes([db_data[0] ^ 1]) + db_data[1:])
    archive.writestr('music-artifacts/' + fixture['audio_id'] + '.wav', fixture['audio'])
    archive.writestr('visual-assets/' + fixture['image_id'] + '.bin', fixture['image'])
bad_destination = root/'bad-restore'
try: _restore_backup_impl(bad_archive, bad_destination)
except BackupError: pass
else: raise RuntimeError('Corrupt test archive was accepted')
if bad_destination.exists(): raise RuntimeError('Corrupt archive published a destination')
bad_audio_archive = root/'corrupt-audio-fixture.zip'
with zipfile.ZipFile(bad_audio_archive, 'w', compression=zipfile.ZIP_STORED) as archive:
    archive.writestr('manifest.json', json.dumps(manifest).encode('utf-8'))
    archive.writestr('newsrs.sqlite3', db_data)
    archive.writestr('music-artifacts/' + fixture['audio_id'] + '.wav',
                     fixture['audio'][:-1] + bytes([fixture['audio'][-1] ^ 1]))
    archive.writestr('visual-assets/' + fixture['image_id'] + '.bin', fixture['image'])
bad_audio_destination = root/'bad-audio-restore'
try: _restore_backup_impl(bad_audio_archive, bad_audio_destination)
except BackupError: pass
else: raise RuntimeError('Corrupt audio archive was accepted')
if bad_audio_destination.exists(): raise RuntimeError('Corrupt audio published a destination')
acl_parent = root/'acl-parent'; acl_parent.mkdir()
subprocess.run(['icacls', str(acl_parent), '/grant', '*S-1-1-0:(OI)(CI)(RX)'],
               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15)
private = acl_parent/'private'
with hold_directory(acl_parent): create_private_directory(private)
child = private/'child'; child.mkdir()
file = child/'item.txt'; file.write_text('private test data')
try: create_private_directory(private)
except OSError: pass
else: raise RuntimeError('Existing private directory was accepted')
if file.read_text() != 'private test data': raise RuntimeError('Existing private data changed')
check_acl = r"""
$ErrorActionPreference = 'Stop'
$parent = [System.IO.Directory]::GetAccessControl($env:NEWSRS_TEST_ACL_PARENT)
$everyone = 'S-1-1-0'
$hasEveryone = $false
foreach ($rule in $parent.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])) {
  if ($rule.IdentityReference.Value -eq $everyone) { $hasEveryone = $true }
}
if (-not $hasEveryone) { throw 'Test parent did not grant Everyone access' }
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
foreach ($path in @($env:NEWSRS_TEST_ACL_PRIVATE, $env:NEWSRS_TEST_ACL_CHILD, $env:NEWSRS_TEST_ACL_FILE)) {
  $acl = if ($path -eq $env:NEWSRS_TEST_ACL_FILE) { [System.IO.File]::GetAccessControl($path) } else { [System.IO.Directory]::GetAccessControl($path) }
  if ($path -eq $env:NEWSRS_TEST_ACL_PRIVATE -and -not $acl.AreAccessRulesProtected) { throw 'DACL was not protected' }
  $owner = ([System.Security.Principal.NTAccount]::new($acl.Owner)).Translate([System.Security.Principal.SecurityIdentifier]).Value
  if ($path -eq $env:NEWSRS_TEST_ACL_PRIVATE -and $owner -ne $user) { throw 'Unexpected owner' }
  $sids = [System.Collections.Generic.HashSet[string]]::new()
  foreach ($rule in $acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])) {
    [void]$sids.Add($rule.IdentityReference.Value)
    if ($rule.AccessControlType -ne 'Allow' -or (($rule.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::FullControl) -ne [System.Security.AccessControl.FileSystemRights]::FullControl)) { throw 'Unexpected ACL rights' }
  }
  if ($sids.Count -ne 2 -or -not $sids.Contains($user) -or -not $sids.Contains('S-1-5-18')) { throw 'Unexpected ACL identities' }
}
"""
acl_env = dict(os.environ, NEWSRS_TEST_ACL_PARENT=str(acl_parent), NEWSRS_TEST_ACL_PRIVATE=str(private),
               NEWSRS_TEST_ACL_CHILD=str(child), NEWSRS_TEST_ACL_FILE=str(file))
ps = pathlib.Path(os.environ['SystemRoot'])/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
acl_check = subprocess.run([str(ps), '-NoProfile', '-NonInteractive', '-Command', check_acl], env=acl_env,
               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
if acl_check.returncode: raise RuntimeError('ACL inspection failed: ' + acl_check.stderr.decode(errors='replace'))
require_private_directory_acl(private)
try: require_private_directory_acl(acl_parent)
except OSError: pass
else: raise RuntimeError('Directory with wider ACL was accepted')
subprocess.run(['icacls', str(private), '/grant', '*S-1-1-0:(OI)(CI)(RX)'],
               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15)
try: require_private_directory_acl(private)
except OSError: pass
else: raise RuntimeError('Modified private directory ACL was accepted')
print(json.dumps({'symbolic_link_checked': symlink_checked, 'directory_link_checked': directory_link_checked,
                  'ancestor_link_checked': ancestor_link_checked, 'private_acl_checked': True,
                  'input_symlink_checked': input_symlink_checked, 'synthetic_full_restore': True,
                  'corrupt_restore_rejected': True, 'restored_audio_and_image': True,
                  'unfinished_jobs_interrupted_only_in_restore': True, 'corrupt_audio_rejected': True,
                  'synthetic_backup_created': True, 'invalid_source_media_rejected': True,
                  'internal_visual_read_verified': True, 'internal_visual_import_verified': True,
                  'internal_visual_cancel_verified': True, 'private_acl_validator_verified': True,
                  'visual_private_acl_enforced': True, 'internal_visual_delete_verified': True,
                  'fresh_private_visual_import_verified': True, 'visual_http_roundtrip_verified': True,
                  'visual_ancestor_guard_verified': True, 'windows_track_playlist_verified': True,
                  'restored_media_usable_by_app': True, 'live_database_snapshot_verified': True,
                  'backup_destination_and_media_acl_verified': True}))
'''
        primitive_script = root/'backup-primitives-test.py'
        primitive_script.write_text(backup_primitives, encoding='utf-8')
        primitive_check = subprocess.run([str(python), '-I', '-X', 'utf8', str(primitive_script),
                        str(installed), str(root/'backup-primitives'), str(Path(__file__).resolve().parent)], env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        if primitive_check.returncode:
            raise RuntimeError('Windows backup primitive check failed: ' + primitive_check.stderr.decode('utf-8', errors='replace'))
        primitive_result = json.loads(primitive_check.stdout)
        with closing(socket.socket()) as listener: listener.bind(('127.0.0.1', 18765))
        process = browser = None
        try:
            with (root/'application.log').open('wb') as log:
                process = subprocess.Popen([os.environ['COMSPEC'], '/d', '/c', str(shortcut)], env=env,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
                wait_for(lambda: app_ready(process), timeout=60)
                browser=Browser(root);browser.run('POST','/url',{'url':BASE+'/'})
                browser.element('nav[aria-label="Hlavní navigace"]')
                browser.click('aside nav li:nth-child(2) button')
                browser.click('button[aria-label="Spravovat zdroje"]')
                browser.fill('#feed-title','Fiktivní zdroj')
                browser.fill('#feed-url','https://example.org/newsrs-test.xml')
                browser.click('form.feed-form button[type="submit"]')
                feeds=wait_for(lambda: json.loads(request(BASE+'/api/v1/feeds')[1]) or None)
                if len(feeds)!=1 or feeds[0]['title']!='Fiktivní zdroj':raise RuntimeError('Browser did not save the test feed.')
                open_model_settings(browser)
                def model_download_controls(require_enabled):
                    return browser.run('POST', '/execute/sync', {'script': '''
const text = document.body.textContent;
const find = label => [...document.querySelectorAll('button')].find(x => x.textContent.trim() === label);
const download = find('Stáhnout nebo pokračovat'), local = find('Převzít místní modely');
return text.includes('generování a převzetí místního enginu zde zatím nejsou dostupné') &&
  !!download && !!local && download.disabled === !arguments[0] && local.disabled;
''', 'args': [require_enabled]})
                wait_for(lambda: model_download_controls(False))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const label = [...document.querySelectorAll('label')].find(x => x.textContent.includes('Seznámil/a jsem se s podmínkami této konkrétní verze modelu.'));
if (!label) return false; label.querySelector('input').click(); return true;
''', 'args': []}))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const button = [...document.querySelectorAll('button')].find(x => x.textContent.trim() === 'Uložit potvrzení');
if (!button || button.disabled) return false; button.click(); return true;
''', 'args': []}))
                wait_for(lambda: model_download_controls(True))
                model_state = json.loads(request(BASE+'/api/v1/models')[1])
                if not model_state['download_supported'] or not model_state['removal_supported'] or model_state['download']['running']:
                    raise RuntimeError('Windows model availability or idle status differs')
                # Only disposable synthetic bytes are created in the test installation.
                variant = model_state['variants'][0]['name']
                vae = model_state['sources'][1]['files'][1]['name']
                create_files = '''
import pathlib, sys
installed, data = map(pathlib.Path, sys.argv[1:3])
sys.path.insert(0, str(installed / 'app' / 'backend'))
from newsrs.windows_files import create_private_directory, hold_directory
from newsrs.model_catalog import REVISION
current = data
for part in ('models', 'yue2-gguf', REVISION):
    with hold_directory(current): create_private_directory(current / part)
    current /= part
(current / sys.argv[3]).write_bytes(b'synthetic model')
(current / sys.argv[4]).write_bytes(b'synthetic vae')
(current / (sys.argv[3] + '.part')).write_bytes(b'model partial')
(current / (sys.argv[4] + '.part')).write_bytes(b'vae partial')
'''
                subprocess.run([str(python), '-I', '-c', create_files, str(installed), str(data), variant, vae],
                               env=env, stdin=subprocess.DEVNULL, check=True, timeout=30)
                browser.click('aside nav li:nth-child(4) button')
                open_model_settings(browser)
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const summary = [...document.querySelectorAll('summary')].find(x => x.textContent.includes('Začít přípravu souborů znovu'));
if (!summary) return false; summary.click(); return true;
''', 'args': []}))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const label = [...document.querySelectorAll('label')].find(x => x.textContent.includes('Chci odstranit rozpracované části.'));
if (!label) return false; label.querySelector('input').click(); return true;
''', 'args': []}))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const button = [...document.querySelectorAll('button')].find(x => x.textContent.trim() === 'Odstranit rozpracované části');
if (!button || button.disabled) return false; button.click(); return true;
''', 'args': []}))
                wait_for(lambda: 'Rozpracované části byly odstraněny' in browser.run('POST', '/execute/sync',
                         {'script':'return document.body.textContent;', 'args': []}))
                after_reset = json.loads(request(BASE+'/api/v1/models')[1])
                if (not after_reset['variants'][0]['sources'][1]['present']
                        or after_reset['variants'][0]['sources'][1]['partial_bytes'] is not None
                        or not after_reset['sources'][1]['files'][1]['present']
                        or after_reset['sources'][1]['files'][1]['partial_bytes'] is not None):
                    raise RuntimeError('Browser reset did not preserve completed files')
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const summary = [...document.querySelectorAll('summary')].find(x => x.textContent.includes('Odstranit tuto variantu z NewsRS'));
if (!summary) return false; summary.click(); return true;
''', 'args': []}))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const label = [...document.querySelectorAll('label')].find(x => x.textContent.includes('Chci odstranit uvedenou variantu.'));
if (!label) return false; label.querySelector('input').click();
const button = [...document.querySelectorAll('button')].find(x => x.textContent.trim() === 'Odstranit variantu');
return !!button;
''', 'args': []}))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const button = [...document.querySelectorAll('button')].find(x => x.textContent.trim() === 'Odstranit variantu');
if (!button || button.disabled) return false; button.click(); return true;
''', 'args': []}))
                wait_for(lambda: 'Varianta byla odstraněna' in browser.run('POST', '/execute/sync',
                         {'script':'return document.body.textContent;', 'args': []}))
                state_after = json.loads(request(BASE+'/api/v1/models')[1])
                if state_after['variants'][0]['sources'][1]['present'] or not state_after['sources'][1]['files'][1]['present']:
                    raise RuntimeError('Browser removal did not preserve the VAE')
                print(json.dumps({'windows_model_download_controls_and_consent_verified':True}), flush=True)
                browser.click('aside nav li:nth-child(3) button')
                browser.click_text('Ruční tvorba a fronta generování')
                browser.click_text('Generování a skladby')
                def unavailable_generation():
                    return browser.run('POST', '/execute/sync', {'script': '''
const message = 'Generování hudby zatím není na tomto systému dostupné.';
const button = [...document.querySelectorAll('button')].find(x => x.textContent.trim() === 'Zařadit generování');
return document.body.textContent.includes(message) && !!button && button.disabled;
''', 'args': []})
                wait_for(unavailable_generation)
                browser.click('aside nav li:nth-child(6) button')
                visual_data = root/'backup-primitives'/'fresh-parent'/'fresh-media-data'
                image_path = next((visual_data/'visual-assets').glob('*.bin'))
                upload_path = root/'synthetic-image.png'; upload_path.write_bytes(image_path.read_bytes())
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return !!document.querySelector('#visual-file') && !document.querySelector('#visual-file').disabled", 'args': []}))
                browser.fill('#visual-file', str(upload_path))
                def click_text(label):
                    return browser.run('POST', '/execute/sync', {'script': """
const button = [...document.querySelectorAll('button')].find(x => x.textContent.trim() === arguments[0] && !x.disabled);
if (!button) return false; button.click(); return true;
""", 'args': [label]})
                def click_uploaded_restore():
                    return browser.run('POST', '/execute/sync', {'script': """
const button = document.querySelector('#restore-file')?.closest('form')?.querySelector('button[type="submit"]');
if (!button || button.disabled) return false; button.click(); return true;
""", 'args': []})
                wait_for(lambda: click_text('Importovat médium'))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return document.body.textContent.includes('Médium je uložené v knihovně.')", 'args': []}))
                assets = json.loads(request(BASE+'/api/v1/visual/assets')[1])
                if len(assets) != 1:
                    raise RuntimeError('Expected one synthetic image in the library')
                image_id = assets[0]['id']
                image_content = upload_path.read_bytes()
                if request(BASE+f'/api/v1/visual/assets/{image_id}/content')[1] != image_content:
                    raise RuntimeError('Original synthetic image content differed')
                wait_for(lambda: click_text('Přidat do scény'))
                wait_for(lambda: click_text('Spustit místní náhled'))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': """
const image = document.querySelector('[aria-label="Náhled scény"] img');
return !!image && image.complete && image.naturalWidth > 0 && image.naturalHeight > 0;
""", 'args': []}))
                wait_for(lambda: click_text('Ukončit náhled'))
                wait_for(lambda: click_text('Odebrat ze scény'))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return ![...document.querySelectorAll('button')].some(x => x.textContent.trim() === 'Odebrat ze scény')", 'args': []}))
                open_settings_area(browser, 8)
                def backup_controls():
                    return browser.run('POST', '/execute/sync', {'script': '''
const panel = [...document.querySelectorAll('section')].find(x => x.querySelector('h2')?.textContent === 'Záloha a obnova');
if (!panel || !panel.textContent.includes('Případné zbytky je nutné zkontrolovat a odstranit ručně.')) return false;
return [...panel.querySelectorAll('button')].some(x => x.textContent.trim() === 'Vytvořit zálohu' && !x.disabled) &&
       !!panel.querySelector('#restore-file');
''', 'args': []})
                wait_for(backup_controls)
                wait_for(lambda: click_text('Vytvořit zálohu'))
                def completed_backup():
                    state = json.loads(request(BASE+'/api/v1/backups')[1])
                    if state['status']['state'] == 'failed': raise RuntimeError('Backup failed: '+str(state['status']['error']))
                    return state if state['status']['state'] == 'complete' and state['backups'] else None
                backup = wait_for(completed_backup, timeout=60)
                if not backup['restore_available'] or not backup['selection_available'] or not backup['verification_available'] or backup['verification_cleanup_available']:
                    raise RuntimeError('Windows backup capabilities are incorrect')
                wait_for(lambda: click_text('Zkontrolovat zálohu'))
                def completed_verification():
                    state = json.loads(request(BASE+'/api/v1/backups/verification')[1])
                    if state['state'] == 'failed': raise RuntimeError('Backup verification failed: '+str(state['error']))
                    return state if state['state'] == 'complete' and not state['running'] else None
                checked = wait_for(completed_verification, timeout=60)
                if checked['backup_id'] != backup['backups'][0]['id']:
                    raise RuntimeError('Verification checked a different backup')
                if list((data/'backups').glob('.newsrs-verify-*')):
                    raise RuntimeError('Completed verification left a temporary copy')
                if json.loads(request(BASE+'/api/v1/backups')[1])['restores']:
                    raise RuntimeError('Verification published a restored dataset')
                bad_id = str(uuid4()); bad_backup = data/'backups'/(bad_id+'.zip')
                bad_backup.write_bytes(b'not a zip')
                try:
                    wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const button = document.querySelector(`button[aria-label="Zkontrolovat zálohu ${arguments[0]}"]`);
if (!button || button.disabled) return false; button.click(); return true;
''', 'args': [bad_id[:8]]}))
                    def failed_verification():
                        state = json.loads(request(BASE+'/api/v1/backups/verification')[1])
                        return state if state['backup_id'] == bad_id and state['state'] == 'failed' and not state['running'] else None
                    wait_for(failed_verification, timeout=60)
                    if list((data/'backups').glob('.newsrs-verify-*')):
                        raise RuntimeError('Failed verification left a temporary copy')
                finally:
                    bad_backup.unlink()
                archive_bytes = request(BASE+'/api/v1/backups/'+backup['backups'][0]['id']+'/download')[1]
                with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                    if 'newsrs.sqlite3' not in archive.namelist() or 'manifest.json' not in archive.namelist():
                        raise RuntimeError('Downloaded backup is incomplete')
                    copied_db = root/'downloaded-backup.sqlite3'; copied_db.write_bytes(archive.read('newsrs.sqlite3'))
                with closing(sqlite3.connect(copied_db)) as db:
                    if db.execute('SELECT count(*) FROM feeds').fetchone()[0] != 1:
                        raise RuntimeError('Downloaded backup did not contain the saved feed')
                upload = root/'downloaded-backup.zip'; upload.write_bytes(archive_bytes)
                browser.fill('#restore-file', str(upload))
                wait_for(click_uploaded_restore)
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return document.body.textContent.includes('Obnova do nové složky je dokončena.')", 'args': []}), timeout=60)
                state = json.loads(request(BASE+'/api/v1/backups')[1])
                if len(state['restores']) != 1: raise RuntimeError('Restored dataset is not listed')
                restored_path = Path(state['restores'][0]['directory'])
                with closing(sqlite3.connect(restored_path/'newsrs.sqlite3')) as db:
                    if db.execute('SELECT count(*) FROM feeds').fetchone()[0] != 1:
                        raise RuntimeError('Restored database did not contain the saved feed')
                if list((data/'backup-incoming').iterdir()): raise RuntimeError('Uploaded archive was not cleaned up')
                damaged = root/'damaged-backup.zip'; damaged.write_bytes(b'not a zip')
                browser.fill('#restore-file', str(damaged))
                wait_for(click_uploaded_restore)
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return !![...document.querySelectorAll('[role=alert]')].find(x => x.textContent.includes('Zálohu nelze bezpečně obnovit.') && x.textContent.includes('před opakováním zkontrolujte obnovené složky.'))", 'args': []}), timeout=30)
                if list((data/'backup-incoming').iterdir()): raise RuntimeError('Invalid uploaded archive was not cleaned up')
                if len(json.loads(request(BASE+'/api/v1/backups')[1])['restores']) != 1:
                    raise RuntimeError('Invalid archive changed the restored datasets')
                backup_file = data/'backups'/(backup['backups'][0]['id']+'.zip')
                linked_backup = backup_file.with_suffix('.link'); os.link(backup_file, linked_backup)
                try:
                    if json.loads(request(BASE+'/api/v1/backups')[1])['backups']:
                        raise RuntimeError('Hard-linked backup was listed')
                    try: request(BASE+'/api/v1/backups/'+backup['backups'][0]['id']+'/download')
                    except urllib.error.HTTPError as error:
                        if error.code != 409: raise
                    else: raise RuntimeError('Hard-linked backup could be downloaded')
                finally: linked_backup.unlink()
                backup_dir = data/'backups'
                subprocess.run(['icacls', str(backup_dir), '/grant', '*S-1-1-0:(OI)(CI)(RX)'],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15)
                try:
                    try: request(BASE+'/api/v1/backups')
                    except urllib.error.HTTPError as error:
                        if error.code != 409: raise
                    else: raise RuntimeError('Backup directory with wide ACL was accepted')
                finally:
                    subprocess.run(['icacls', str(backup_dir), '/remove:g', '*S-1-1-0'],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15)
                if len(json.loads(request(BASE+'/api/v1/backups')[1])['backups']) != 1:
                    raise RuntimeError('Backup did not reappear after security checks')
                browser.click('aside nav li:nth-child(2) button')
                browser.fill('#feed-title', 'Zdroj po záloze')
                browser.fill('#feed-url', 'https://example.org/after-backup.xml')
                browser.click('form.feed-form button[type="submit"]')
                wait_for(lambda: len(json.loads(request(BASE+'/api/v1/feeds')[1])) == 2)
                open_settings_area(browser, 6)
                browser.run('POST', '/execute/sync', {'script': 'window.confirm = () => true;', 'args': []})
                wait_for(lambda: click_text('Použít při dalším spuštění'))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return document.body.textContent.includes('Výběr je připraven pro další spuštění.')", 'args': []}))
                if len(json.loads(request(BASE+'/api/v1/feeds')[1])) != 2:
                    raise RuntimeError('Dataset changed before restart')
                browser.close();browser=None
                process.send_signal(signal.CTRL_BREAK_EVENT)
                process.wait(timeout=30);process=None;wait_listener_closed()
                wait_for(lambda: b'Application shutdown complete.' in (root/'application.log').read_bytes(), timeout=15)
                if not (data/'newsrs.sqlite3').is_file():raise RuntimeError('Fresh database was not created.')
                process=subprocess.Popen([os.environ['COMSPEC'], '/d', '/c', str(shortcut)], env=env,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
                wait_for(lambda: app_ready(process),timeout=60)
                after_restart = json.loads(request(BASE+'/api/v1/feeds')[1])
                if len(after_restart) != 1 or after_restart[0]['id'] != feeds[0]['id']:
                    raise RuntimeError('Restored dataset was not selected on restart')
                restored_assets = json.loads(request(BASE+'/api/v1/visual/assets')[1])
                if (len(restored_assets) != 1 or restored_assets[0]['id'] != image_id
                        or request(BASE+f'/api/v1/visual/assets/{image_id}/content')[1] != image_content):
                    raise RuntimeError('Restored image could not be read after restart')
                print(json.dumps({'restored_image_available_after_restart': True,
                                  'restored_image_matches_original': True}), flush=True)
                browser=Browser(root);browser.run('POST','/url',{'url':BASE+'/'})
                open_settings_area(browser, 6)
                browser.run('POST', '/execute/sync', {'script': 'window.confirm = () => true;', 'args': []})
                wait_for(lambda: click_text('Při dalším spuštění použít původní data'))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return document.body.textContent.includes('Výběr je připraven pro další spuštění.')", 'args': []}))
                browser.close();browser=None
                stop(process,tree=True);process=None;wait_listener_closed()
                process=subprocess.Popen([os.environ['COMSPEC'], '/d', '/c', str(shortcut)], env=env,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
                wait_for(lambda: app_ready(process),timeout=60)
                if len(json.loads(request(BASE+'/api/v1/feeds')[1])) != 2:
                    raise RuntimeError('Original dataset was not selected on restart')
                if request(BASE+f'/api/v1/visual/assets/{image_id}/content')[1] != image_content:
                    raise RuntimeError('Original image changed after restore and dataset switching')
                stop(process,tree=True);process=None;wait_listener_closed()
                # Use the earlier restored synthetic dataset as the source for
                # a new backup and restore through the installed application.
                restored_audio_data = root/'backup-primitives'/'restored-test'
                restored_env = dict(env, NEWSRS_DATA_DIR=str(restored_audio_data))
                process=subprocess.Popen([os.environ['COMSPEC'], '/d', '/c', str(shortcut)], env=restored_env,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
                wait_for(lambda: app_ready(process), timeout=60)
                restored_playlist = json.loads(request(BASE+'/api/v1/playlist')[1])
                if len(restored_playlist['entries']) != 1:
                    raise RuntimeError('Restored synthetic playlist is not available')
                restored_entry = restored_playlist['entries'][0]
                saved_audio = (restored_audio_data/'music-artifacts'/(restored_entry['artifact_id']+'.wav')).read_bytes()
                if request(BASE+'/api/v1/playlist/entries/'+restored_entry['id']+'/audio')[1] != saved_audio:
                    raise RuntimeError('Restored audio delivered to player differs')
                browser=Browser(root);browser.run('POST','/url',{'url':BASE+'/'})
                open_settings_area(browser, 8)
                wait_for(backup_controls)
                wait_for(lambda: click_text('Vytvořit zálohu'))
                audio_backup = wait_for(completed_backup, timeout=60)
                audio_archive = request(BASE+'/api/v1/backups/'+audio_backup['backups'][0]['id']+'/download')[1]
                audio_upload = root/'audio-backup.zip'; audio_upload.write_bytes(audio_archive)
                browser.fill('#restore-file', str(audio_upload))
                wait_for(click_uploaded_restore)
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return document.body.textContent.includes('Obnova do nové složky je dokončena.')", 'args': []}), timeout=60)
                audio_restores = json.loads(request(BASE+'/api/v1/backups')[1])['restores']
                if len(audio_restores) != 1:
                    raise RuntimeError('Synthetic audio restore was not listed')
                audio_restored_path = Path(audio_restores[0]['directory'])
                browser.run('POST', '/execute/sync', {'script': 'window.confirm = () => true;', 'args': []})
                wait_for(lambda: click_text('Použít při dalším spuštění'))
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
                    "return document.body.textContent.includes('Výběr je připraven pro další spuštění.')", 'args': []}))
                browser.close();browser=None
                process.send_signal(signal.CTRL_BREAK_EVENT)
                process.wait(timeout=30);process=None;wait_listener_closed()
                process=subprocess.Popen([os.environ['COMSPEC'], '/d', '/c', str(shortcut)], env=restored_env,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
                wait_for(lambda: app_ready(process), timeout=60)
                after_audio_restore = json.loads(request(BASE+'/api/v1/playlist')[1])
                if len(after_audio_restore['entries']) != 1 or after_audio_restore['entries'][0]['id'] != restored_entry['id']:
                    raise RuntimeError('Synthetic audio playlist did not survive UI restore and selection')
                if (audio_restored_path/'music-artifacts'/(restored_entry['artifact_id']+'.wav')).read_bytes() != saved_audio:
                    raise RuntimeError('UI-restored audio differs from the original synthetic file')
                if request(BASE+'/api/v1/playlist/entries/'+restored_entry['id']+'/audio')[1] != saved_audio:
                    raise RuntimeError('UI-restored audio delivered to player differs')
                browser=Browser(root);browser.run('POST','/url',{'url':BASE+'/'})
                downloads = root/'track-downloads'; downloads.mkdir()
                browser.run('POST', '/goog/cdp/execute', {'cmd': 'Page.setDownloadBehavior',
                    'params': {'behavior': 'allow', 'downloadPath': str(downloads)}})
                browser.click('aside nav li:nth-child(4) button')
                track_id = restored_entry['artifact_id']
                download_selector = f'a[download="newsrs-{track_id}.wav"]'
                browser.element(download_selector)
                before_tracks = json.loads(request(BASE+'/api/v1/tracks?artifact_id='+track_id)[1])
                browser.click(download_selector)
                downloaded = downloads / f'newsrs-{track_id}.wav'
                wait_for(lambda: downloaded.is_file() and downloaded.stat().st_size == len(saved_audio), timeout=30)
                if downloaded.read_bytes() != saved_audio:
                    raise RuntimeError('Browser download differs from synthetic track')
                after_tracks = json.loads(request(BASE+'/api/v1/tracks?artifact_id='+track_id)[1])
                if len(before_tracks) != 1 or len(after_tracks) != 1 or before_tracks[0]['status'] != after_tracks[0]['status']:
                    raise RuntimeError('Track state changed during download')
                if len(json.loads(request(BASE+'/api/v1/playlist')[1])['entries']) != 1:
                    raise RuntimeError('Playlist changed during download')
                print(json.dumps({'windows_installed_browser_track_download_verified': True}), flush=True)
                browser.click('aside nav li:nth-child(5) button')
                selector = 'button[aria-label^="Přehrát playlist od 1."]'
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const button = document.querySelector(arguments[0]); return !!button && !button.disabled;
''', 'args': [selector]}))
                browser.click(selector)
                restored_playback = wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const audio = document.querySelector('audio');
if (!audio || audio.paused || audio.error || audio.currentTime < 1) return null;
return {time: audio.currentTime, duration: audio.duration};
''', 'args': []}), timeout=20)
                if not 1 <= restored_playback['time'] < restored_playback['duration'] or restored_playback['duration'] < 5:
                    raise RuntimeError('Restored synthetic browser audio did not advance')
                browser.click('button[aria-label="Zastavit"]')
                browser.close();browser=None
                process.send_signal(signal.CTRL_BREAK_EVENT)
                process.wait(timeout=30);process=None;wait_listener_closed()
                print(json.dumps({'ui_backup_restore_selected_audio_matches_original':True,
                                  'restored_playlist_audio_matches_file':True,
                                  'restored_synthetic_browser_playback_advanced':True}), flush=True)
                playback_env = dict(env, NEWSRS_DATA_DIR=str(failure_dir))
                process=subprocess.Popen([os.environ['COMSPEC'], '/d', '/c', str(shortcut)], env=playback_env,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
                wait_for(lambda: app_ready(process), timeout=60)
                browser=Browser(root); browser.run('POST', '/url', {'url': BASE+'/'})
                browser.run('POST', '/execute/sync', {'script': '''
window.newsrsOriginalFetch = window.fetch;
window.fetch = function(input, options) {
  const url = typeof input === 'string' ? input : input.url;
  if (url.startsWith('/api/v1/tracks?'))
    return Promise.resolve(new Response(JSON.stringify({detail:'syntetický výpadek'}),
      {status:503, headers:{'Content-Type':'application/json'}}));
  return window.newsrsOriginalFetch.call(this, input, options);
};
''', 'args': []})
                browser.click('aside nav li:nth-child(5) button')
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
return document.body.textContent.includes('Nabídku skladeb se nepodařilo načíst.') &&
       document.querySelector('#playlist-track')?.disabled === true;
''', 'args': []}))
                selector = 'button[aria-label^="Přehrát playlist od 1."]'
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const button = document.querySelector(arguments[0]); return !!button && !button.disabled;
''', 'args': [selector]}))
                browser.click(selector)
                playback = wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const audio = document.querySelector('audio');
if (!audio || audio.paused || audio.error || audio.currentTime < 1) return null;
return {time: audio.currentTime, duration: audio.duration, muted: audio.muted};
''', 'args': []}), timeout=20)
                if not 1 <= playback['time'] < playback['duration'] or playback['duration'] < 5 or playback['muted']:
                    raise RuntimeError('Synthetic browser playback did not advance as expected')
                browser.click('button[aria-label="Zastavit"]')
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const button = document.querySelector('button[aria-label^="Odebrat skladbu"]');
return !!button && !button.disabled;
''', 'args': []}))
                browser.click('button[aria-label^="Odebrat skladbu"]')
                wait_for(lambda: len(json.loads(request(BASE+'/api/v1/playlist')[1])['entries']) == 0)
                browser.run('POST', '/execute/sync', {'script': 'window.fetch = window.newsrsOriginalFetch;', 'args': []})
                browser.run('POST', '/execute/sync', {'script': '''
const section = [...document.querySelectorAll('section')].find(s => s.textContent.includes('Pořadí skladeb'));
const button = [...section.querySelectorAll('button')].find(b => b.textContent.trim() === 'Obnovit');
button.click();
''', 'args': []})
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const selector = document.querySelector('#playlist-track');
return !!selector && !selector.disabled && !document.body.textContent.includes('Nabídku skladeb se nepodařilo načíst.');
''', 'args': []}))
                browser.run('POST', '/execute/sync', {'script': '''
window.fetch = function(input, options) {
  const url = typeof input === 'string' ? input : input.url;
  if (url.startsWith('/api/v1/music/jobs?'))
    return Promise.resolve(new Response(JSON.stringify({detail:'syntetický výpadek fronty'}),
      {status:503, headers:{'Content-Type':'application/json'}}));
  return window.newsrsOriginalFetch.call(this, input, options);
};
''', 'args': []})
                browser.click('aside nav li:nth-child(4) button')
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const queue = [...document.querySelectorAll('section')].find(s => [...s.querySelectorAll('h2')].some(h => h.textContent.trim() === 'Fronta generování'));
return !!queue && queue.textContent.includes('Frontu úloh se nepodařilo načíst.') &&
       !queue.textContent.includes('Na této stránce nejsou žádné úlohy.') &&
       document.body.textContent.includes('Generování hudby zatím není na tomto systému dostupné.') &&
       !!document.querySelector('#track-library ul.article-list li');
''', 'args': []}))
                browser.run('POST', '/execute/sync', {'script': 'window.fetch = window.newsrsOriginalFetch;', 'args': []})
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const queue = [...document.querySelectorAll('section')].find(s => [...s.querySelectorAll('h2')].some(h => h.textContent.trim() === 'Fronta generování'));
return !!queue && !queue.textContent.includes('Frontu úloh se nepodařilo načíst.') && !!queue.querySelector('ul.article-list li');
''', 'args': []}), timeout=20)
                browser.click('aside nav li:nth-child(3) button')
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const select = document.querySelector('#lyric-article');
return !!select && !select.disabled && select.options.length > 1 && !!document.querySelector('#lyrics-list ul.article-list li');
''', 'args': []}))
                browser.run('POST', '/execute/sync', {'script': '''
const select = document.querySelector('#lyric-article');
select.value = select.options[1].value;
select.dispatchEvent(new Event('change', {bubbles:true}));
window.newsrsSelectedSource = select.value;
''', 'args': []})
                browser.fill('#lyric-title', 'Rozepsaný zkušební text')
                browser.fill('#lyric-body', 'Rozepsaná zkušební sloka')
                browser.run('POST', '/execute/sync', {'script': '''
window.fetch = function(input, options) {
  const url = typeof input === 'string' ? input : input.url;
  if (url.startsWith('/api/v1/articles?decision=selected'))
    return Promise.resolve(new Response(JSON.stringify({detail:'syntetický výpadek zpráv'}),
      {status:503, headers:{'Content-Type':'application/json'}}));
  return window.newsrsOriginalFetch.call(this, input, options);
};
const panel = document.querySelector('#lyric-article').closest('section');
[...panel.querySelectorAll('button')].find(b => b.textContent.trim() === 'Obnovit').click();
''', 'args': []})
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const select = document.querySelector('#lyric-article'), panel = select?.closest('section');
return !!panel && panel.textContent.includes('Potvrzené zprávy se nepodařilo načíst.') && select.disabled &&
       panel.querySelector('button[type="submit"]').disabled && !!document.querySelector('#lyrics-list ul.article-list li') &&
       document.querySelector('#lyric-title').value === 'Rozepsaný zkušební text' &&
       document.querySelector('#lyric-body').value === 'Rozepsaná zkušební sloka';
''', 'args': []}))
                browser.run('POST', '/execute/sync', {'script': '''
window.fetch = window.newsrsOriginalFetch;
const panel = document.querySelector('#lyric-article').closest('section');
[...panel.querySelectorAll('button')].find(b => b.textContent.trim() === 'Obnovit').click();
''', 'args': []})
                wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const select = document.querySelector('#lyric-article'), panel = select?.closest('section');
return !!panel && !select.disabled && select.value === window.newsrsSelectedSource &&
       !panel.querySelector('button[type="submit"]').disabled &&
       document.querySelector('#lyric-title').value === 'Rozepsaný zkušební text' &&
       document.querySelector('#lyric-body').value === 'Rozepsaná zkušební sloka';
''', 'args': []}), timeout=20)
                browser.close();browser=None
                process.send_signal(signal.CTRL_BREAK_EVENT)
                process.wait(timeout=30);process=None;wait_listener_closed()
            before, schema_read_attempts=read_schema_when_available(data/'newsrs.sqlite3')
            with closing(sqlite3.connect(data/'newsrs.sqlite3')) as database:
                database.execute("UPDATE alembic_version SET version_num='unsupported-test-schema'");database.commit()
            refusal=subprocess.run([str(python),'-I','-X','utf8',str(launcher)],env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=30)
            if refusal.returncode==0:raise RuntimeError('Existing unsupported schema was silently accepted.')
            with closing(sqlite3.connect(data/'newsrs.sqlite3')) as database:
                if database.execute('SELECT version_num FROM alembic_version').fetchone()[0]!='unsupported-test-schema':
                    raise RuntimeError('Existing database was silently migrated.')
                database.execute('UPDATE alembic_version SET version_num=?',(before,));database.commit()
            uninstaller=installed/'unins000.exe'
            if not uninstaller.is_file():raise RuntimeError('Uninstaller missing.')
            subprocess.run([str(uninstaller),'/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART'],env=env,
                           stdin=subprocess.DEVNULL,check=True,timeout=120)
            if not (data/'newsrs.sqlite3').is_file():raise RuntimeError('Uninstall removed user data.')
            with closing(sqlite3.connect(data/'newsrs.sqlite3')) as database:
                if database.execute('SELECT COUNT(*) FROM feeds').fetchone()[0]!=2:raise RuntimeError('Uninstall changed user data.')
            print(json.dumps({'ok':True,'installer_sha256':installer_hash,'fresh_database':True,'browser_saved_feed':True,
                'restart_preserved_feed':True,'unsupported_schema_not_migrated':True,'uninstall_preserved_data':True,
                'default_user_data_directory':True,'unrelated_python_environment_ignored':True,
                'graceful_ctrl_break_shutdown':True,
                'schema_read_attempts_after_forced_stop':schema_read_attempts,
                'failed_fresh_initialization_left_no_database':True,
                'fresh_initialization_succeeded_on_retry':True,
                'windows_backup_creation_and_download_verified':True,
                'windows_generation_limitation_shown_in_browser':True,
                'windows_visual_browser_preview_verified':True,
                'windows_backup_space_and_no_overwrite_primitives':True,
                'windows_archive_file_extraction_and_collision_checked':True,
                'windows_archive_symlink_checked':primitive_result['symbolic_link_checked'],
                'windows_archive_parent_held_against_rename':True,
                'windows_archive_parent_link_checked':primitive_result['directory_link_checked'],
                'windows_archive_guarded_tree_rename_blocked':True,
                'windows_archive_guarded_tree_other_process_rename_blocked':True,
                'windows_archive_guarded_ancestor_link_checked':primitive_result['ancestor_link_checked'],
                'windows_private_directory_acl_checked':primitive_result['private_acl_checked'],
                'windows_archive_input_concurrent_write_and_rename_blocked':True,
                'windows_archive_input_hardlink_rejected':True,
                'windows_archive_input_symlink_checked':primitive_result['input_symlink_checked'],
                'windows_internal_synthetic_database_restore':primitive_result['synthetic_full_restore'],
                'windows_internal_corrupt_restore_rejected':primitive_result['corrupt_restore_rejected'],
                'windows_internal_restored_audio_and_image':primitive_result['restored_audio_and_image'],
                'windows_internal_unfinished_jobs_interrupted_only_in_restore':primitive_result['unfinished_jobs_interrupted_only_in_restore'],
                'windows_internal_corrupt_audio_restore_rejected':primitive_result['corrupt_audio_rejected'],
                'windows_internal_synthetic_backup_created':primitive_result['synthetic_backup_created'],
                'windows_internal_invalid_source_media_rejected':primitive_result['invalid_source_media_rejected'],
                'windows_internal_visual_read_verified':primitive_result['internal_visual_read_verified'],
                'windows_internal_visual_import_verified':primitive_result['internal_visual_import_verified'],
                'windows_internal_visual_cancel_verified':primitive_result['internal_visual_cancel_verified'],
                'windows_private_acl_validator_verified':primitive_result['private_acl_validator_verified'],
                'windows_visual_private_acl_enforced':primitive_result['visual_private_acl_enforced'],
                'windows_internal_visual_delete_verified':primitive_result['internal_visual_delete_verified'],
                'windows_fresh_private_visual_import_verified':primitive_result['fresh_private_visual_import_verified'],
                'windows_visual_http_roundtrip_verified':primitive_result['visual_http_roundtrip_verified'],
                'windows_visual_ancestor_guard_verified':primitive_result['visual_ancestor_guard_verified'],
                'windows_track_playlist_verified':primitive_result['windows_track_playlist_verified'],
                'windows_restored_media_usable_by_app':primitive_result['restored_media_usable_by_app'],
                'windows_live_database_snapshot_verified':primitive_result['live_database_snapshot_verified'],
                'windows_backup_destination_and_media_acl_verified':primitive_result['backup_destination_and_media_acl_verified'],
                'windows_synthetic_browser_playback_advanced':True,
                'windows_playlist_editable_during_library_failure':True,
                'windows_music_queue_error_distinct_and_recovers':True,
                'windows_lyric_source_outage_draft_and_recovery':True,
                'network_rss_used':False,'windows_11_tested':False}),flush=True)
        except BaseException:
            log_path=root/'application.log'
            if log_path.is_file():
                print('Application diagnostic tail:\n'+'\n'.join(log_path.read_text(errors='replace').splitlines()[-30:]),file=sys.stderr)
            raise
        finally:
            if browser:browser.close()
            if process:stop(process,tree=True)


if __name__=='__main__':main()
