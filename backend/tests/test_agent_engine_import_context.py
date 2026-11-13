import sys

import pytest

from newsrs import agent_engine_import_context as context,engine_install,music_runtime
from test_engine_install import installed_fixture

pytestmark=pytest.mark.skipif(not sys.platform.startswith('linux'),reason='Linux local engine import')


def sources(tmp_path,monkeypatch):
    root=tmp_path/'source';root.mkdir(mode=0o700)
    for name in engine_install.FILES:
        path=root/name;path.write_bytes(('synthetic-'+name).encode());path.chmod(0o700 if name=='yue-synth' else 0o600)
    data=tmp_path/'data';data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(data));monkeypatch.setattr(music_runtime,'studio_engine_dir',lambda:root)
    return root,data


def test_snapshot_is_read_only_and_changes_on_source_replacement(tmp_path,monkeypatch):
    root,data=sources(tmp_path,monkeypatch)
    first=context.snapshot()
    assert first.source=='ready' and first.target=='absent' and first.source_bytes>0 and len(first.source_identity)==64
    assert not (data/'engines').exists() and str(root) not in first.model_dump_json()
    path=root/'yue-synth';path.write_bytes(b'synthetic-replaced');path.chmod(0o700)
    second=context.snapshot()
    assert second.source=='ready' and second.source_identity!=first.source_identity


def test_missing_busy_and_escaping_symlink_are_not_ready(tmp_path,monkeypatch):
    root,_=sources(tmp_path,monkeypatch)
    (root/'yue-synth').unlink()
    assert context.snapshot().source=='missing'
    (root/'yue-synth').symlink_to('/etc/passwd')
    assert context.snapshot().source=='unavailable'
    assert engine_install._lock.acquire(blocking=False)
    try:assert context.snapshot().source=='busy'
    finally:engine_install._lock.release()


def test_guarded_import_rejects_changed_source_and_never_overwrites(installed_fixture):
    _,source,_=installed_fixture
    first=context.snapshot();assert first.source=='ready' and first.target=='absent'
    (source/'yue-synth').write_bytes(b'changed-synthetic')
    with pytest.raises(engine_install.EngineInstallError,match='změnil'):
        engine_install.import_local_engine(expected_source_identity=first.source_identity,expected_source_bytes=first.source_bytes)
    assert music_runtime.managed_engine_state()[0]=='absent'
    (source/'yue-synth').write_bytes(b'fixture-engine')
    current=context.snapshot()
    assert engine_install.import_local_engine(expected_source_identity=current.source_identity,expected_source_bytes=current.source_bytes)=={'created':True}
    with pytest.raises(engine_install.EngineInstallError,match='změnil'):
        engine_install.import_local_engine(expected_source_identity=current.source_identity,expected_source_bytes=current.source_bytes)
    assert music_runtime.managed_engine_state()[0]=='present'


def test_guarded_import_expiry_leaves_no_published_engine(installed_fixture,monkeypatch):
    first=context.snapshot()
    monkeypatch.setattr(engine_install.time,'time',lambda:100.0)
    with pytest.raises(engine_install.EngineInstallError,match='vypršela'):
        engine_install.import_local_engine(expected_source_identity=first.source_identity,expected_source_bytes=first.source_bytes,deadline=100.0)
    assert music_runtime.managed_engine_state()[0]=='absent'


def test_publication_guard_can_reject_after_copy_without_publishing(installed_fixture):
    from contextlib import contextmanager
    base,_,_=installed_fixture;first=context.snapshot()
    @contextmanager
    def blocked():
        raise engine_install.EngineInstallError('Pravidlo se změnilo.')
        yield
    with pytest.raises(engine_install.EngineInstallError,match='Pravidlo'):
        engine_install.import_local_engine(expected_source_identity=first.source_identity,expected_source_bytes=first.source_bytes,publish_guard=blocked)
    assert music_runtime.managed_engine_state()[0]=='absent'
    assert not any(path.name.startswith('.import-') for path in (base/'engines/yue2.cpp').iterdir())
