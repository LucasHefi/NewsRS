import hashlib
import os
from pathlib import Path
import shutil

import pytest
from fastapi.testclient import TestClient

from newsrs import engine_install, music_runtime
from newsrs.engine_install import EngineInstallError, import_local_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.yue_worker import LIBRARIES, WorkerError, verified_files


@pytest.fixture
def installed_fixture(tmp_path, monkeypatch):
    base = tmp_path / 'data'; base.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(base))
    upgrade_database(base / 'newsrs.sqlite3')
    home = tmp_path / 'home'; home.mkdir()
    monkeypatch.setattr(Path, 'home', lambda: home)
    source = tmp_path / 'studio'; source.mkdir()
    hashes = {}
    for name in engine_install.FILES:
        path = source / name
        if name in LIBRARIES:
            target = source / (name + '.test')
            target.write_bytes(('fixture-' + name).encode())
            path.symlink_to(target.name)
        else:
            path.write_bytes(b'fixture-engine'); path.chmod(0o700)
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    weights = home / '.local/share/localhost-recording-studio/models/yue2-3b/gguf'
    weights.mkdir(parents=True)
    for key, name in [('model','YuE2-3B-Q8_0.gguf'), ('vae','YuE2-Vae-F32.gguf')]:
        value = ('fixture-' + key).encode(); (weights / name).write_bytes(value)
        hashes[key] = hashlib.sha256(value).hexdigest()
    monkeypatch.setattr(music_runtime, 'LOCAL_HASHES', hashes)
    monkeypatch.setattr(music_runtime, 'studio_engine_dir', lambda: source)
    return base, source, home


def test_copy_is_verified_atomic_and_independent_of_studio_engine(installed_fixture):
    base, source, _home = installed_fixture
    assert music_runtime.managed_engine_state()[0] == 'absent'
    assert import_local_engine() == {'created': True}
    state, destination = music_runtime.managed_engine_state()
    assert state == 'present'
    assert {item.name for item in destination.iterdir()} == set(engine_install.FILES)
    assert all(not (destination / name).is_symlink() and (destination / name).stat().st_nlink == 1 for name in engine_install.FILES)
    assert all((destination / name).stat().st_mode & 0o077 == 0 for name in engine_install.FILES)
    shutil.rmtree(source)
    runtime = music_runtime.runtime_for_source('local_studio')
    assert runtime is not None and runtime.engine_dir == destination
    with verified_files(runtime): pass
    assert import_local_engine() == {'created': False}
    assert not any(x.name.startswith('.import-') for x in destination.parent.iterdir())


def test_rejects_changed_source_and_never_overwrites_existing(installed_fixture):
    base, source, _home = installed_fixture
    (source / 'yue-synth').write_bytes(b'changed')
    with pytest.raises(EngineInstallError, match='součet'):
        import_local_engine()
    assert music_runtime.managed_engine_state()[0] == 'absent'
    parent = base / 'engines/yue2.cpp'
    assert not any(x.name.startswith('.import-') for x in parent.iterdir())
    (source / 'yue-synth').write_bytes(b'fixture-engine')
    assert import_local_engine() == {'created': True}
    target = music_runtime.managed_engine_state()[1] / 'yue-synth'
    target.write_bytes(b'tampered')
    with pytest.raises(EngineInstallError, match='součet'):
        import_local_engine()
    assert target.read_bytes() == b'tampered'
    with pytest.raises(WorkerError):
        with verified_files(music_runtime.runtime_for_source('local_studio')): pass


def test_symlinked_library_or_target_is_not_followed(installed_fixture, tmp_path):
    base, source, _home = installed_fixture
    outside = tmp_path / 'outside'; outside.mkdir()
    (base / 'engines').symlink_to(outside, target_is_directory=True)
    assert music_runtime.managed_engine_state()[0] == 'unsafe'
    with pytest.raises(EngineInstallError): import_local_engine()
    assert list(outside.iterdir()) == []
    (base / 'engines').unlink()
    library = source / LIBRARIES[0]; library.unlink()
    foreign = outside / 'foreign'; foreign.write_bytes(b'foreign')
    library.symlink_to(foreign)
    with pytest.raises(EngineInstallError, match='mimo'):
        import_local_engine()
    assert foreign.read_bytes() == b'foreign'


def test_bad_installed_path_blocks_fallback_and_http_import_works(installed_fixture):
    base, source, _home = installed_fixture
    client = TestClient(app)
    assert client.get('/api/v1/models').json()['managed_engine_state'] == 'absent'
    assert client.get('/api/v1/music/runtime').json()['engine_location'] == 'local_studio'
    result = client.post('/api/v1/models/engine/import-local')
    assert result.status_code == 200 and result.json()['created'] is True
    assert client.get('/api/v1/models').json()['managed_engine_state'] == 'present'
    assert client.get('/api/v1/music/runtime').json()['engine_location'] == 'newsrs'
    target = music_runtime.managed_engine_state()[1]
    library = target / LIBRARIES[0]; library.unlink(); library.symlink_to(source / LIBRARIES[0])
    assert music_runtime.managed_engine_state()[0] == 'unsafe'
    assert music_runtime.runtime_for_source('local_studio') is None
    assert client.get('/api/v1/music/runtime').json()['engine_location'] is None
    assert client.post('/api/v1/models/engine/import-local').status_code == 409


def test_publish_collision_does_not_replace_existing_folder(installed_fixture, monkeypatch):
    base, source, _home = installed_fixture
    def competing(parent, stage):
        os.mkdir(engine_install.ENGINE_REVISION, 0o700, dir_fd=parent)
        return False
    monkeypatch.setattr(engine_install, '_publish', competing)
    with pytest.raises(EngineInstallError): import_local_engine()
    parent = base / 'engines/yue2.cpp'
    assert (parent / engine_install.ENGINE_REVISION).is_dir()
    assert list((parent / engine_install.ENGINE_REVISION).iterdir()) == []
    assert not any(path.name.startswith('.import-') for path in parent.iterdir())


def test_managed_engine_works_with_managed_model_files(installed_fixture):
    base, source, home = installed_fixture
    assert import_local_engine() == {'created': True}
    shutil.rmtree(source)
    root = base / 'models' / 'yue2-gguf' / music_runtime.REVISION
    root.mkdir(parents=True, mode=0o700)
    for folder in (base / 'models', base / 'models' / 'yue2-gguf', root): folder.chmod(0o700)
    source_weights = home / '.local/share/localhost-recording-studio/models/yue2-3b/gguf'
    for filename in ('YuE2-3B-Q8_0.gguf', 'YuE2-Vae-F32.gguf'):
        (root / filename).write_bytes((source_weights / filename).read_bytes())
        (root / filename).chmod(0o600)
    runtime = music_runtime.runtime_for_source('managed')
    assert runtime is not None and runtime.engine_dir == music_runtime.managed_engine_state()[1]
    with verified_files(runtime): pass


def test_after_publication_fsync_error_never_deletes_published_engine(installed_fixture, monkeypatch):
    base, _source, _home = installed_fixture
    real_publish = engine_install._publish
    with monkeypatch.context() as scoped:
        def publish_then_break_sync(parent, stage):
            result = real_publish(parent, stage)
            scoped.setattr(engine_install.os, 'fsync', lambda _fd: (_ for _ in ()).throw(OSError('synthetic error')))
            return result
        scoped.setattr(engine_install, '_publish', publish_then_break_sync)
        with pytest.raises(EngineInstallError): import_local_engine()
    target = base / 'engines/yue2.cpp' / engine_install.ENGINE_REVISION
    assert {item.name for item in target.iterdir()} == set(engine_install.FILES)


def test_unsupported_platform_does_not_offer_engine(installed_fixture, monkeypatch):
    monkeypatch.setattr(music_runtime.sys, 'platform', 'win32')
    assert music_runtime.managed_engine_state()[0] == 'unsupported'
    assert music_runtime.runtime_for_source('local_studio') is None
