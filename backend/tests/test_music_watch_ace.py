"""Narrow watcher verifier: current owner, bounded messages and fail-closed use."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import socket
import threading
import pytest

from newsrs import acestep_catalog, acestep_settings, acestep_worker, music_watch_ace
from newsrs.music_watch import Reporter


@contextmanager
def watcher(tmp_path):
    token='1'*32
    fd=os.open(tmp_path/'.music-watch.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    fcntl.flock(fd,fcntl.LOCK_EX);os.write(fd,token.encode())
    Reporter(tmp_path,token)('waiting')
    server=music_watch_ace.Server(tmp_path,token);server.start()
    try:yield server,fd,token
    finally:server.close();os.close(fd)


def test_watcher_checks_candidate_current_config_and_liveness(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    candidate=str(tmp_path/'synthetic-model')
    @contextmanager
    def verified(runtime):
        assert runtime.root==Path(candidate)
        yield
    monkeypatch.setattr(acestep_worker,'verified_files',verified)
    monkeypatch.setattr(acestep_catalog,'runtime_at_root',lambda root:object() if root==candidate else None)
    with watcher(tmp_path) as (server,fd,token):
        assert not music_watch_ace.request(tmp_path,'preflight',candidate,timeout=2)
        assert music_watch_ace.request(tmp_path,'verify_candidate',candidate,timeout=2)
        assert not music_watch_ace.request(tmp_path,'verify_current',candidate,timeout=2)
        _path,version=acestep_settings.save(candidate,None)
        assert music_watch_ace.request(tmp_path,'preflight',candidate,timeout=2)
        assert music_watch_ace.request(tmp_path,'verify_current',candidate,timeout=2)
        assert not music_watch_ace.request(tmp_path,'run_anything',candidate,timeout=2)
        monkeypatch.setenv('NEWSRS_ACESTEP_ROOT',str(tmp_path/'different'))
        assert not music_watch_ace.request(tmp_path,'verify_candidate',candidate,timeout=2)
        monkeypatch.delenv('NEWSRS_ACESTEP_ROOT')
        acestep_settings.save(None,version)
        assert not music_watch_ace.request(tmp_path,'preflight',candidate,timeout=2)
        fcntl.flock(fd,fcntl.LOCK_UN)
        assert not music_watch_ace.request(tmp_path,'verify_candidate',candidate,timeout=2)
        fcntl.flock(fd,fcntl.LOCK_EX)
        path=server.path
    assert not path.exists()


def test_malformed_and_wrong_identity_requests_never_execute_verification(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));called=[]
    monkeypatch.setattr(acestep_worker,'verified_files',lambda _runtime:called.append(True))
    with watcher(tmp_path) as (server,_fd,token):
        for payload in ({'operation':'verify_candidate','root':'/tmp/example','instance':'2'*32},
                        {'operation':'execute','root':'/tmp/example','instance':token},
                        {'operation':'verify_candidate','root':'relative','instance':token},
                        {'operation':'verify_candidate','root':'/tmp/example','instance':token,'command':'sh'}):
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
                connection.settimeout(2);connection.connect(server.address())
                connection.sendall(json.dumps(payload).encode()+b'\n')
                assert connection.recv(100)==b''
        assert not called


def test_busy_verifier_does_not_block_preflight(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    candidate=str(tmp_path/'model');acestep_settings.save(candidate,None)
    begun=threading.Event();release=threading.Event()
    @contextmanager
    def verified(_runtime):
        begun.set();release.wait(5);yield
    monkeypatch.setattr(acestep_worker,'verified_files',verified)
    monkeypatch.setattr(acestep_catalog,'runtime_at_root',lambda _root:object())
    with watcher(tmp_path):
        result=[];thread=threading.Thread(target=lambda:result.append(music_watch_ace.request(tmp_path,'verify_current',candidate,timeout=5)))
        thread.start();assert begun.wait(2)
        try:
            assert music_watch_ace.request(tmp_path,'preflight',candidate,timeout=2)
            assert not music_watch_ace.request(tmp_path,'verify_current',candidate,timeout=2)
        finally:release.set();thread.join(timeout=5)
        assert result==[True]


def test_change_of_config_during_verification_is_rejected(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    candidate=str(tmp_path/'model');_path,token=acestep_settings.save(candidate,None)
    @contextmanager
    def verified(_runtime):
        acestep_settings.save(str(tmp_path/'new-model'),token)
        yield
    monkeypatch.setattr(acestep_worker,'verified_files',verified)
    with watcher(tmp_path):
        assert not music_watch_ace.request(tmp_path,'verify_current',candidate,timeout=2)


def test_existing_socket_name_is_never_removed_or_replaced(tmp_path):
    server=music_watch_ace.Server(tmp_path,'3'*32)
    server.path.write_text('keep this file')
    with pytest.raises(OSError):server.start()
    assert server.path.read_text()=='keep this file'


def test_socket_swap_does_not_change_symlink_target(tmp_path,monkeypatch):
    target=tmp_path/'unrelated';target.write_text('keep');target.chmod(0o644)
    actual=os.chmod
    def swap(name,mode,*,dir_fd=None,follow_symlinks=True):
        assert dir_fd is not None and follow_symlinks is False
        os.unlink(name,dir_fd=dir_fd);os.symlink(target,name,dir_fd=dir_fd)
        return actual(name,mode,dir_fd=dir_fd,follow_symlinks=follow_symlinks)
    monkeypatch.setattr(music_watch_ace.os,'chmod',swap)
    server=music_watch_ace.Server(tmp_path,'4'*32)
    with pytest.raises((OSError,NotImplementedError,ValueError)):server.start()
    assert target.read_text()=='keep' and target.stat().st_mode & 0o777 == 0o644
    assert server.path.is_symlink()


def test_reply_is_rejected_if_watcher_loses_its_lock(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    candidate=str(tmp_path/'model');begun=threading.Event();release=threading.Event()
    @contextmanager
    def verified(_runtime):begun.set();release.wait(5);yield
    monkeypatch.setattr(acestep_worker,'verified_files',verified)
    with watcher(tmp_path) as (_server,fd,_token):
        result=[];thread=threading.Thread(target=lambda:result.append(music_watch_ace.request(tmp_path,'verify_candidate',candidate,timeout=5)))
        thread.start();assert begun.wait(2)
        try:
            fcntl.flock(fd,fcntl.LOCK_UN);release.set();thread.join(timeout=5)
            assert result==[False]
        finally:release.set();thread.join(timeout=5);fcntl.flock(fd,fcntl.LOCK_EX)
