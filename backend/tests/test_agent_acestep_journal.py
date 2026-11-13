from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import json
import zipfile
import pytest
from newsrs import acestep_settings, agent_acestep_journal as journal
from newsrs.backup_bundle import create_backup, restore_backup
from test_job_queue import fixture_queue


def test_private_journal_concurrency_policy_and_restore(tmp_path,monkeypatch):
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        data={'request_id':str(uuid4()),'root':str(tmp_path/'private-checkout'),'expected_token':None,'expected_policy_revision':0}
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:journal.propose(data),range(4)))
        assert all(r==results[0] for r in results) and len(journal.read().requests)==1
        assert (tmp_path/journal.NAME).stat().st_mode & 0o077 == 0
        with pytest.raises(journal.JournalError):journal.propose({**data,'root':str(tmp_path/'different')})
        assert journal.set_policy('direct',0)==(1,'direct')
        with pytest.raises(journal.JournalError):journal.set_policy('review',0)
        with pytest.raises(journal.JournalError):journal.propose({**data,'request_id':str(uuid4())})
        assert journal.reject(data['request_id']).status=='rejected'
        assert journal.reject(data['request_id']).status=='rejected'
        archive=tmp_path/'save.zip';create_backup(tmp_path,archive)
        with zipfile.ZipFile(archive) as z:
            assert all(journal.NAME not in n for n in z.namelist())
            assert all(data['root'].encode() not in z.read(n) for n in z.namelist())
        restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        assert journal.read().requests==[] and journal.read().mode=='review'
    finally:engine.dispose()


def test_journal_detects_setting_change_and_unsafe_file(tmp_path,monkeypatch):
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        data={'request_id':str(uuid4()),'root':str(tmp_path/'target'),'expected_token':None,'expected_policy_revision':0}
        acestep_settings.save(str(tmp_path/'existing'),None)
        with pytest.raises(journal.JournalError):journal.propose(data)
        assert not (tmp_path/journal.NAME).exists()
        sentinel=tmp_path/'other';sentinel.write_text('unchanged')
        (tmp_path/journal.NAME).symlink_to(sentinel)
        with pytest.raises(acestep_settings.SettingsError):journal.read()
        assert sentinel.read_text()=='unchanged'
    finally:engine.dispose()


def test_journal_rejects_invalid_persisted_records(tmp_path,monkeypatch):
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        journal.propose({'request_id':str(uuid4()),'root':None,'expected_token':None,'expected_policy_revision':0})
        path=tmp_path/journal.NAME;data=json.loads(path.read_text());data['requests'][0]['expected_policy_revision']=5
        path.write_text(json.dumps(data))
        with pytest.raises(journal.JournalError):journal.read()
    finally:engine.dispose()


def test_lost_response_after_publication_is_recovered(tmp_path,monkeypatch):
    import os,stat
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    original=journal.os.fsync;failed=[]
    def fail_once(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not failed:
            failed.append(True);raise OSError('simulated lost response')
        return original(fd)
    monkeypatch.setattr(journal.os,'fsync',fail_once)
    data={'request_id':str(uuid4()),'root':str(tmp_path/'runtime'),'expected_token':None,'expected_policy_revision':0}
    try:
        with pytest.raises(acestep_settings.SettingsError):journal.propose(data)
        receipt=journal.propose(data)
        assert receipt.status=='pending' and len(journal.read().requests)==1
    finally:engine.dispose()


def test_approval_execution_and_replay(tmp_path,monkeypatch):
    from contextlib import contextmanager
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    data={'request_id':str(uuid4()),'root':str(tmp_path/'candidate'),'expected_token':None,'expected_policy_revision':0}
    visits=[]
    @contextmanager
    def verify(path):
        visits.append(path);yield lambda:visits.append('checked')
    try:
        journal.propose(data)
        with pytest.raises(journal.JournalError):journal.execute(data['request_id'],verify)
        assert journal.approve(data['request_id']).status=='approved'
        assert journal.read().requests[0].status=='approved' and acestep_settings.read()==(None,None)
        result=journal.execute(data['request_id'],verify)
        assert result.status=='completed' and result.result_token==acestep_settings.read()[1]
        assert visits==[data['root'],'checked']
        assert journal.execute(data['request_id'],verify)==result and len(visits)==2
        with pytest.raises(journal.JournalError):journal.reject(data['request_id'])
        changed=acestep_settings.save(str(tmp_path/'other'),result.result_token)
        assert journal.get(data['request_id'])==result and acestep_settings.read()==changed
    finally:engine.dispose()


def test_reconcile_applied_and_uncertain_after_interruption(tmp_path,monkeypatch):
    from contextlib import contextmanager
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    @contextmanager
    def verify(_):yield lambda:None
    try:
        data={'request_id':str(uuid4()),'root':str(tmp_path/'candidate'),'expected_token':None,'expected_policy_revision':0}
        journal.propose(data);journal.approve(data['request_id'])
        original=acestep_settings._save_locked
        def interrupted(*args):
            original(*args);raise RuntimeError('lost after setting publication')
        monkeypatch.setattr(acestep_settings,'_save_locked',interrupted)
        with pytest.raises(RuntimeError):journal.execute(data['request_id'],verify)
        assert journal.read().requests[0].status=='applying'
        result=journal.get(data['request_id']);assert result.status=='completed' and result.result_token==acestep_settings.read()[1]
        second={'request_id':str(uuid4()),'root':None,'expected_token':result.result_token,'expected_policy_revision':0}
        journal.propose(second);journal.approve(second['request_id'])
        def before(*args):raise RuntimeError('lost before setting publication')
        monkeypatch.setattr(acestep_settings,'_save_locked',before)
        with pytest.raises(RuntimeError):journal.execute(second['request_id'],verify)
        monkeypatch.setattr(acestep_settings,'_save_locked',original)
        assert journal.get(second['request_id']).status=='uncertain'
        assert journal.execute(second['request_id'],verify).status=='uncertain'
        assert acestep_settings.read()[0]==data['root']
    finally:engine.dispose()


def test_policy_setting_change_and_verification_race_block_execution(tmp_path,monkeypatch):
    from contextlib import contextmanager
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    data={'request_id':str(uuid4()),'root':str(tmp_path/'candidate'),'expected_token':None,'expected_policy_revision':0}
    @contextmanager
    def racing(_):
        acestep_settings.save(str(tmp_path/'later'),None)
        yield lambda:None
    try:
        journal.propose(data);journal.approve(data['request_id'])
        with pytest.raises(journal.JournalError):journal.execute(data['request_id'],racing)
        assert journal.get(data['request_id']).status=='approved'
        assert acestep_settings.read()[0]==str(tmp_path/'later')
        journal.set_policy('direct',0)
        assert journal.approve(data['request_id']).status=='approved'
        with pytest.raises(journal.JournalError):journal.execute(data['request_id'],racing)
        assert journal.reject(data['request_id']).status=='rejected'
    finally:engine.dispose()


def test_concurrent_execution_and_invalid_completed_receipt(tmp_path,monkeypatch):
    from contextlib import contextmanager
    from threading import Barrier
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    data={'request_id':str(uuid4()),'root':str(tmp_path/'candidate'),'expected_token':None,'expected_policy_revision':0}
    barrier=Barrier(2)
    @contextmanager
    def verify(_):
        barrier.wait(timeout=10)
        yield lambda:None
    try:
        journal.propose(data);journal.approve(data['request_id'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:journal.execute(data['request_id'],verify),range(2)))
        assert results[0]==results[1] and results[0].status=='completed'
        path=tmp_path/journal.NAME;value=json.loads(path.read_text());value['requests'][0]['result_token']='0'*64
        path.write_text(json.dumps(value))
        with pytest.raises(journal.JournalError):journal.read()
    finally:engine.dispose()


def test_direct_mode_executes_without_user_approval(tmp_path,monkeypatch):
    from contextlib import contextmanager
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    @contextmanager
    def verified(_):yield lambda:None
    try:
        assert journal.set_policy('direct',0)==(1,'direct')
        data={'request_id':str(uuid4()),'root':None,'expected_token':None,'expected_policy_revision':1}
        assert journal.propose(data).status=='pending'
        assert journal.execute(data['request_id'],verified).status=='completed'
        assert acestep_settings.read()[0] is None and acestep_settings.read()[1] is not None
    finally:engine.dispose()


def test_local_review_and_dispatch_verifies_candidate_and_dataset(tmp_path,monkeypatch):
    from contextlib import contextmanager
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from newsrs.agent_hls_status import _dataset_tag
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    monkeypatch.setattr('newsrs.music_api.external_acestep',lambda:False)
    calls=[]
    @contextmanager
    def verified(runtime):calls.append(str(runtime.root));yield 'checked-files'
    monkeypatch.setattr('newsrs.acestep_worker.verified_files',verified)
    monkeypatch.setattr('newsrs.acestep_worker.verify_unchanged',lambda files:calls.append(files))
    ui=TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
    data={'request_id':str(uuid4()),'root':str(tmp_path/'candidate'),'expected_token':None,'expected_policy_revision':0}
    base='/api/v1/agent-acestep-settings/requests/'+data['request_id']
    try:
        proposed=journal.propose(data)
        detail=ui.get(base)
        assert detail.status_code==200 and detail.json()==proposed.model_dump()
        assert detail.headers['cache-control']=='private, no-store'
        assert ui.get(base,headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
        assert ui.get('/api/v1/agent-acestep-settings/requests/not-a-uuid').status_code==409
        assert ui.get('/api/v1/agent-acestep-settings/requests/'+str(uuid4())).status_code==409
        assert ui.post(base+'/accept').json()['status']=='approved'
        assert acestep_settings.read()==(None,None) and not calls
        assert ui.post(base+'/dispatch',json={'dataset_tag':'0'*64}).status_code==409
        assert acestep_settings.read()==(None,None) and not calls
        result=ui.post(base+'/dispatch',json={'dataset_tag':_dataset_tag()})
        assert result.status_code==200,result.text
        assert result.json()['status']=='completed' and calls==[data['root'],'checked-files']
        assert ui.get(base).json()==result.json()
        assert acestep_settings.read()[0]==data['root']
        assert ui.post(base+'/dispatch',json={'dataset_tag':_dataset_tag()}).json()==result.json()
        assert len(calls)==2
    finally:ui.close();engine.dispose()


def test_local_dispatch_honors_environment_override(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from newsrs.agent_hls_status import _dataset_tag
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_ACESTEP_ROOT',str(tmp_path/'overridden'))
    ui=TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
    data={'request_id':str(uuid4()),'root':None,'expected_token':None,'expected_policy_revision':0}
    try:
        journal.propose(data);journal.approve(data['request_id'])
        assert ui.post('/api/v1/agent-acestep-settings/requests/'+data['request_id']+'/dispatch',json={'dataset_tag':_dataset_tag()}).status_code==409
        assert journal.get(data['request_id']).status=='approved' and acestep_settings.read()==(None,None)
    finally:ui.close();engine.dispose()


def test_agent_dispatch_recovers_after_lost_response(tmp_path,monkeypatch):
    from contextlib import contextmanager
    import httpx
    from newsrs import agent_acestep_dispatch as dispatcher
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    data={'request_id':str(uuid4()),'root':None,'expected_token':None,'expected_policy_revision':0}
    @contextmanager
    def verify(_):yield lambda:None
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def stream(self,*args,**kwargs):
            journal.execute(data['request_id'],verify)
            raise httpx.ReadTimeout('synthetic lost response')
    monkeypatch.setattr(dispatcher.httpx,'Client',Client)
    try:
        journal.propose(data);journal.approve(data['request_id'])
        result=dispatcher.dispatch(data['request_id'])
        assert result.status=='completed' and result.result_token==acestep_settings.read()[1]
        assert dispatcher.dispatch(data['request_id'])==result
    finally:engine.dispose()
