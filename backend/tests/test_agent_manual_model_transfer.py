import sys
from threading import Event, Thread

import pytest

from newsrs import agent_manual_model_transfer as control, model_downloads

pytestmark=pytest.mark.skipif(not sys.platform.startswith('linux'),reason='Linux model transfer manager')


class Running:
    def is_alive(self):return True


def test_only_the_observed_manual_transfer_can_be_signalled(monkeypatch):
    manager=model_downloads.DownloadManager();manager._thread=Running();manager._operation='download';manager._model='yue2-3b-q8_0'
    first=control.snapshot(manager)
    assert first.state=='running' and first.cancel_requested is False
    assert control.snapshot(manager).transfer_id==first.transfer_id
    manager._cancel=Event()
    second=control.snapshot(manager)
    assert second.transfer_id!=first.transfer_id
    assert control.cancel_if_current(first.transfer_id,first.operation,first.model,manager)=='stale'
    assert not manager._cancel.is_set()
    assert control.cancel_if_current(second.transfer_id,'import',second.model,manager)=='stale'
    assert control.cancel_if_current(second.transfer_id,second.operation,second.model,manager)=='requested'
    assert control.cancel_if_current(second.transfer_id,second.operation,second.model,manager)=='already_requested'
    assert control.snapshot(manager).cancel_requested is True


def test_agent_and_other_process_transfers_are_not_called_manual(monkeypatch):
    manager=model_downloads.DownloadManager();manager._thread=Running();manager._operation='import';manager._model='yue2-3b-q8_0'
    manual=control.snapshot(manager);manager._agent_request='synthetic-agent-request'
    agent=control.snapshot(manager)
    assert agent.state=='agent_managed' and agent.transfer_id is None
    assert control.cancel_if_current(manual.transfer_id,manual.operation,manual.model,manager)=='stale'
    assert not manager._cancel.is_set()
    manager._thread=None;monkeypatch.setattr(model_downloads,'_locked_by_other_instance',lambda:True)
    assert control.snapshot(manager).state=='external'
    monkeypatch.setattr(model_downloads,'_locked_by_other_instance',lambda:False)
    assert control.snapshot(manager).state=='idle'


def test_real_thread_receives_only_the_current_cancel_event(monkeypatch):
    manager=model_downloads.DownloadManager();manager._operation='import';manager._model='yue2-3b-q8_0'
    received=Event()
    def worker():
        if manager._cancel.wait(5):received.set()
    manager._thread=Thread(target=worker);manager._thread.start()
    try:
        current=control.snapshot(manager)
        assert control.cancel_if_current(current.transfer_id,current.operation,current.model,manager)=='requested'
        assert received.wait(5)
    finally:manager._cancel.set();manager._thread.join(timeout=5)
    assert not manager._thread.is_alive()


def test_expired_deadline_does_not_signal_transfer(monkeypatch):
    manager=model_downloads.DownloadManager();manager._thread=Running();manager._operation='download';manager._model='yue2-3b-q8_0'
    current=control.snapshot(manager)
    monkeypatch.setattr(control.time,'time',lambda:100.0)
    assert control.cancel_if_current(current.transfer_id,current.operation,current.model,manager,deadline=100.0)=='stale'
    assert not manager._cancel.is_set()


def test_manager_start_and_cancellation_use_real_thread_and_disposable_files(tmp_path,monkeypatch):
    import os
    from newsrs.model_catalog import ModelFile
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    monkeypatch.setattr(model_downloads,'FILES',(ModelFile('synthetic.gguf',1,'a'*64,'test'),))
    manager=model_downloads.DownloadManager();entered=Event()
    def synthetic_run(root_fd,lock_fd,cancel,operation,files):
        try:
            entered.set()
            assert cancel.wait(5)
            with manager._guard:manager._state='cancelled'
        finally:os.close(lock_fd);os.close(root_fd)
    monkeypatch.setattr(manager,'_run',synthetic_run)
    try:
        manager.start('download','yue2-3b-q8_0');assert entered.wait(5)
        first=control.snapshot(manager)
        assert first.state=='running' and first.operation=='download'
        assert control.cancel_if_current(first.transfer_id,first.operation,first.model,manager)=='requested'
        manager._thread.join(timeout=5)
        assert not manager._thread.is_alive() and manager.status()['state']=='cancelled'
        entered.clear();manager.start('download','yue2-3b-q8_0');assert entered.wait(5)
        second=control.snapshot(manager)
        assert second.transfer_id!=first.transfer_id
        assert control.cancel_if_current(first.transfer_id,first.operation,first.model,manager)=='stale'
        assert control.cancel_if_current(second.transfer_id,second.operation,second.model,manager)=='requested'
        manager._thread.join(timeout=5);assert not manager._thread.is_alive()
    finally:manager.close()
