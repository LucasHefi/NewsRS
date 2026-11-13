from concurrent.futures import ThreadPoolExecutor
import os
from uuid import uuid4
import zipfile
import pytest
from newsrs import agent_dataset_journal as journal, dataset_selection as selection
from test_dataset_selection import restored

def proposal(identifier, **changes):
    state=journal.context()
    return journal.Proposal(request_id=str(uuid4()),target=identifier,expected_active=state['active'],
        expected_next=state['next'],expected_revision=state['revision'],expected_policy_revision=state['policy_revision'],**changes)

def test_default_review_and_execution_only_change_next_launch(restored):
    root,identifier,_=restored; data=proposal(identifier)
    assert journal.propose(data).status=='pending'
    with pytest.raises(journal.JournalError):journal.execute(data.request_id)
    assert journal.approve(data.request_id).status=='approved'
    done=journal.execute(data.request_id)
    assert done.status=='completed' and done.result_revision==data.request_id
    assert journal.get(data.request_id)==done and journal.propose(data)==done
    current=selection.selection_state()
    assert current['active']=='' and current['next']=='restores/'+identifier and current['revision']==data.request_id
    assert not (root/'restores'/identifier/journal.NAME).exists()

def test_stale_policy_selection_and_unsafe_target_fail_closed(restored):
    _,identifier,_=restored; data=proposal(identifier);journal.propose(data)
    journal.set_policy('direct',0)
    with pytest.raises(journal.JournalError):journal.approve(data.request_id)
    with pytest.raises(journal.JournalError):journal.execute(data.request_id)
    updated=proposal(identifier);journal.propose(updated)
    selection.select_dataset('original',None)
    with pytest.raises(journal.JournalError):journal.execute(updated.request_id)
    with pytest.raises((ValueError,journal.JournalError,selection.DatasetSelectionError,OSError)):
        journal.propose(proposal(str(uuid4())))

def test_apply_interruption_reconciles_only_exact_marker(restored,monkeypatch):
    _,identifier,_=restored;data=proposal(identifier);journal.propose(data);journal.approve(data.request_id)
    original=selection._write
    def write_then_fail(root,state):original(root,state);raise OSError('simulated lost response')
    monkeypatch.setattr(selection,'_write',write_then_fail)
    with pytest.raises(OSError):journal.execute(data.request_id)
    monkeypatch.setattr(selection,'_write',original)
    assert journal.get(data.request_id).status=='completed'
    second=proposal('original');journal.propose(second);journal.approve(second.request_id)
    def fail_before_write(root,state):raise OSError('before write')
    monkeypatch.setattr(selection,'_write',fail_before_write)
    with pytest.raises(OSError):journal.execute(second.request_id)
    monkeypatch.setattr(selection,'_write',original)
    assert journal.get(second.request_id).status=='uncertain'
    assert journal.execute(second.request_id).status=='uncertain'

def test_concurrent_proposals_and_private_journal(restored):
    root,identifier,_=restored;data=proposal(identifier)
    def submit(_):
        try:return journal.propose(data)
        except selection.DatasetSelectionError:return None
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(submit,range(2)))
    assert any(result is not None for result in results)
    assert journal.propose(data).request_id==data.request_id and len(journal.read().requests)==1
    path=root/journal.NAME;assert path.stat().st_mode & 0o077==0
    path.chmod(0o644)
    with pytest.raises(journal.JournalError):journal.read()
    path.chmod(0o600);path.unlink();path.symlink_to('/etc/passwd')
    with pytest.raises(OSError):journal.read()

def test_journal_is_not_in_backup_or_restored_copy(restored):
    from newsrs.backup_bundle import create_backup,restore_backup
    root,identifier,_=restored;data=proposal(identifier);journal.propose(data)
    archive=root/'with-agent-journal.zip';create_backup(root,archive)
    with zipfile.ZipFile(archive) as source:assert journal.NAME not in source.namelist()
    restore_backup(archive,root/'copy')
    assert not (root/'copy'/journal.NAME).exists()
    assert journal.get(data.request_id).status=='pending'
