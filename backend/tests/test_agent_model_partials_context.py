import os
import sys

import pytest

from newsrs import agent_model_partials_context as context
from newsrs.model_catalog import REVISION,files_for_model

pytestmark=pytest.mark.skipif(not sys.platform.startswith('linux'),reason='Linux model storage')
MODEL='yue2-3b-q8_0'


def directory(root):
    path=root
    for part in ('models','yue2-gguf',REVISION):
        path=path/part;path.mkdir(mode=0o700)
    return path


def test_missing_files_remain_unknown_sizes_and_no_directories_created(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    result=context.snapshot(MODEL)
    assert result.state=='available' and [item.kind for item in result.files]==['model','shared_vae']
    assert all(not item.present and item.size_bytes is None and item.identity is None for item in result.files)
    assert not (tmp_path/'models').exists()


def test_partial_and_shared_vae_have_independent_identities_and_unsafe_is_not_empty(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));root=directory(tmp_path)
    model,vae=files_for_model(MODEL);one=root/(model.name+'.part');two=root/(vae.name+'.part')
    one.write_bytes(b'synthetic-model');one.chmod(0o600);two.write_bytes(b'');two.chmod(0o600)
    before=context.snapshot(MODEL)
    assert before.state=='available' and before.files[0].size_bytes==15 and before.files[1].size_bytes==0
    one.write_bytes(b'changed-model')
    after=context.snapshot(MODEL)
    assert after.files[0].identity!=before.files[0].identity and after.files[1].identity==before.files[1].identity
    two.unlink();two.symlink_to('/etc/passwd')
    unsafe=context.snapshot(MODEL)
    assert unsafe.state=='unsafe' and unsafe.files is None


def test_replacement_during_read_is_never_reported_as_a_valid_snapshot(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));root=directory(tmp_path);model,_=files_for_model(MODEL)
    path=root/(model.name+'.part');path.write_bytes(b'original');path.chmod(0o600)
    replacement=root/'synthetic-replacement';replacement.write_bytes(b'replacement');replacement.chmod(0o600)
    original=context._open_owned
    def swap(directory,name,flags):
        opened=original(directory,name,flags);os.replace(replacement,path);return opened
    monkeypatch.setattr(context,'_open_owned',swap)
    result=context.snapshot(MODEL)
    assert result.state=='unavailable' and result.files is None


def test_guarded_discard_rechecks_the_entire_set_and_preserves_completed_model(tmp_path,monkeypatch):
    from newsrs.model_downloads import DownloadError
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));root=directory(tmp_path);model,vae=files_for_model(MODEL)
    complete=root/model.name;complete.write_bytes(b'finished');complete.chmod(0o600)
    one=root/(model.name+'.part');two=root/(vae.name+'.part')
    one.write_bytes(b'partial');one.chmod(0o600);two.write_bytes(b'vae');two.chmod(0o600)
    before=context.snapshot(MODEL)
    two.write_bytes(b'changed')
    with pytest.raises(DownloadError):context.discard_if_current(before)
    assert one.read_bytes()==b'partial' and two.read_bytes()==b'changed' and complete.read_bytes()==b'finished'
    current=context.snapshot(MODEL)
    assert context.discard_if_current(current)==len(b'partial')+len(b'changed')
    assert not one.exists() and not two.exists() and complete.read_bytes()==b'finished'


def test_download_lock_and_partial_failure_are_not_reported_as_success(tmp_path,monkeypatch):
    import fcntl
    from newsrs.model_downloads import DownloadError
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));root=directory(tmp_path);model,vae=files_for_model(MODEL)
    one=root/(model.name+'.part');two=root/(vae.name+'.part')
    one.write_bytes(b'partial');one.chmod(0o600);two.write_bytes(b'vae');two.chmod(0o600)
    current=context.snapshot(MODEL);lock=os.open(root/'.download.lock',os.O_CREAT|os.O_RDWR,0o600)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with pytest.raises(DownloadError):context.discard_if_current(current)
        assert one.exists() and two.exists()
    finally:os.close(lock)
    original=context.os.unlink;calls=[]
    def fail_second(name,*args,**kwargs):
        calls.append(name)
        if len(calls)==2:raise OSError('synthetic failure')
        return original(name,*args,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(context.os,'unlink',fail_second)
        with pytest.raises(DownloadError) as error:context.discard_if_current(current)
    assert 'část již mohla' in str(error.value) and not one.exists() and two.exists()


def test_expired_discard_does_not_remove_any_partial(tmp_path,monkeypatch):
    from newsrs.model_downloads import DownloadError
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));root=directory(tmp_path);model,_=files_for_model(MODEL)
    partial=root/(model.name+'.part');partial.write_bytes(b'synthetic');partial.chmod(0o600)
    observed=context.snapshot(MODEL)
    monkeypatch.setattr(context.time,'time',lambda:100.0)
    with pytest.raises(DownloadError):context.discard_if_current(observed,deadline=100.0)
    assert partial.read_bytes()==b'synthetic'
