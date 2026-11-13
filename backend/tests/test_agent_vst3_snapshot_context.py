import sys

import pytest

from newsrs import vst3_snapshot_cleanup as cleanup
from test_vst3_snapshot_cleanup import setup,orphan

pytestmark=pytest.mark.skipif(sys.platform!='linux',reason='Linux Flatpak snapshot locking')


def test_context_and_guarded_removal_detect_same_size_change(setup):
    data,_,_=setup;folder=orphan(data)
    first=cleanup.inspect_snapshot(folder.name,'a'*32)
    assert first['size_bytes']==42 and len(first['identity'])==64
    effect=folder/'source.vst3'/'effect.so';effect.write_bytes(b'PLUGIN')
    with pytest.raises(cleanup.SnapshotUnsafe):
        cleanup.remove_snapshot(folder.name,'a'*32,expected_identity=first['identity'],expected_size_bytes=first['size_bytes'])
    assert folder.exists() and effect.read_bytes()==b'PLUGIN'
    second=cleanup.inspect_snapshot(folder.name,'a'*32)
    assert second['identity']!=first['identity'] and second['size_bytes']==first['size_bytes']
    cleanup.remove_snapshot(folder.name,'a'*32,expected_identity=second['identity'],expected_size_bytes=second['size_bytes'])
    assert not folder.exists()


def test_guard_and_expiry_prevent_deletion(setup,monkeypatch):
    from contextlib import contextmanager
    import time
    data,_,_=setup;folder=orphan(data);current=cleanup.inspect_snapshot(folder.name,'a'*32)
    @contextmanager
    def blocked():
        raise cleanup.SnapshotUnsafe()
        yield
    with pytest.raises(cleanup.SnapshotUnsafe):
        cleanup.remove_snapshot(folder.name,'a'*32,expected_identity=current['identity'],expected_size_bytes=current['size_bytes'],mutation_guard=blocked)
    monkeypatch.setattr(time,'time',lambda:100.0)
    with pytest.raises(cleanup.SnapshotUnsafe):
        cleanup.remove_snapshot(folder.name,'a'*32,expected_identity=current['identity'],expected_size_bytes=current['size_bytes'],deadline=100.0)
    assert folder.exists()
