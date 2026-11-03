from pathlib import Path
import os

import pytest

from newsrs.vst3_process import Vst3Error
from newsrs.vst3_snapshot import stage_vst3


def setup_files(tmp_path):
    host=tmp_path/'host';host.write_bytes(b'host-a');host.chmod(0o700)
    plugin=tmp_path/'Test.vst3';(plugin/'Contents').mkdir(parents=True)
    (plugin/'Contents'/'effect.so').write_bytes(b'effect-a')
    return host,plugin


def test_snapshot_is_private_stable_and_content_identifies_both_inputs(tmp_path):
    host,plugin=setup_files(tmp_path)
    with stage_vst3(host,plugin) as first:
        signature=first['signature']; first_host=first['host']; first_plugin=first['plugin']
        assert first_host.read_bytes()==b'host-a'
        assert (first_plugin/'Contents'/'effect.so').read_bytes()==b'effect-a'
        assert first['files']==2
        assert first_host.stat().st_mode & 0o077==0
    assert not first_host.exists()
    with stage_vst3(host,plugin) as second: assert second['signature']==signature
    (plugin/'Contents'/'effect.so').write_bytes(b'effect-b')
    with stage_vst3(host,plugin) as changed: assert changed['signature']!=signature
    (plugin/'Contents'/'effect.so').write_bytes(b'effect-a');host.write_bytes(b'host-b')
    with stage_vst3(host,plugin) as changed: assert changed['signature']!=signature


def test_nested_symlinks_are_rejected(tmp_path):
    host,plugin=setup_files(tmp_path)
    (plugin/'Contents'/'link').symlink_to('/etc/passwd')
    with pytest.raises(Vst3Error, match='nepodporovaný'):
        with stage_vst3(host,plugin): pass


def test_many_empty_directories_are_bounded(tmp_path, monkeypatch):
    host,plugin=setup_files(tmp_path)
    import newsrs.vst3_snapshot as module
    monkeypatch.setattr(module, '_MAX_FILES', 3)
    for index in range(4): (plugin / f'empty-{index}').mkdir()
    with pytest.raises(Vst3Error, match='velikost'):
        with stage_vst3(host,plugin): pass


def test_growing_file_is_rejected_without_copying_extra_bytes(tmp_path, monkeypatch):
    host,plugin=setup_files(tmp_path)
    effect=plugin/'Contents'/'effect.so'; inode=effect.stat().st_ino
    original=os.read
    changed=False
    def grow(fd, count):
        nonlocal changed
        if os.fstat(fd).st_ino == inode and not changed:
            changed=True
            with effect.open('ab') as stream: stream.write(b'changed')
        return original(fd,count)
    monkeypatch.setattr(os,'read',grow)
    with pytest.raises(Vst3Error, match='změnil'):
        with stage_vst3(host,plugin): pass
    assert changed


def test_snapshot_detects_mutation_during_copy(tmp_path, monkeypatch):
    host,plugin=setup_files(tmp_path)
    import newsrs.vst3_snapshot as module
    original=module._copy_file
    def mutate(fd, expected, destination, digest, stats):
        original(fd,expected,destination,digest,stats)
        if destination.name=='effect.so':
            (plugin/'Contents'/'effect.so').write_bytes(b'changed')
    monkeypatch.setattr(module,'_copy_file',mutate)
    with pytest.raises(Vst3Error, match='změnil'):
        with stage_vst3(host,plugin): pass
