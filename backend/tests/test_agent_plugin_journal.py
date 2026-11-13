import json
from uuid import uuid4
import zipfile
import pytest
from newsrs import agent_plugin_journal as journal,plugin_registry as registry
from test_lyric_generation import setup_generation
from test_plugin_registry import copy_plugin

def proposal(action,info,revision=None,**kwargs):
    candidate=action in ('add','update')
    return journal.Proposal(request_id=str(uuid4()),action=action,plugin_id=info['plugin_id'],
        path=kwargs.get('path') if candidate else None,version=info['version'] if candidate else None,
        manifest_sha256=info['manifest_sha256'] if candidate else None,enabled=kwargs.get('enabled'),
        expected_revision=revision,expected_policy_revision=journal.context()['policy_revision'])

def test_reviewed_plugin_lifecycle(setup_generation,tmp_path,monkeypatch):
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST',raising=False);monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',raising=False)
    manifest=copy_plugin(tmp_path);info=journal.inspect(str(manifest))
    request=proposal('add',info,path=str(manifest));assert journal.propose(request).status=='pending'
    with pytest.raises(journal.JournalError):journal.execute(request.request_id)
    assert journal.approve(request.request_id).status=='approved'
    result=journal.execute(request.request_id);assert result.status=='completed'
    assert journal.get(request.request_id)==result and journal.propose(request)==result
    state=journal.context();assert state['revision']==request.request_id and state['plugins'][0]['available']
    disable=proposal('set_enabled',info,state['revision'],enabled=False);journal.propose(disable);journal.approve(disable.request_id);journal.execute(disable.request_id)
    assert journal.context()['plugins'][0]['enabled'] is False
    content=json.loads(manifest.read_text());content['version']='2.0.0';manifest.write_text(json.dumps(content));new=journal.inspect(str(manifest))
    update=proposal('update',new,disable.request_id,path=str(manifest));journal.propose(update);journal.approve(update.request_id);journal.execute(update.request_id)
    assert journal.context()['plugins'][0]['enabled'] is False
    enable=proposal('set_enabled',new,update.request_id,enabled=True);journal.propose(enable);journal.approve(enable.request_id);journal.execute(enable.request_id)
    assert journal.context()['plugins'][0]['enabled'] is True
    remove=proposal('remove',new,enable.request_id);journal.propose(remove);journal.approve(remove.request_id);journal.execute(remove.request_id)
    assert journal.context()['plugins']==[] and manifest.exists()

def test_stale_candidate_policy_and_recovery(setup_generation,tmp_path,monkeypatch):
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST',raising=False);monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',raising=False)
    manifest=copy_plugin(tmp_path);info=journal.inspect(str(manifest));request=proposal('add',info,path=str(manifest));journal.propose(request)
    old=manifest.read_bytes();manifest.write_bytes(old+b' ')
    with pytest.raises((journal.JournalError,registry.RegistryError)):journal.approve(request.request_id)
    manifest.write_bytes(old);journal.approve(request.request_id)
    original=registry._write
    def write_then_fail(root,state):original(root,state);raise OSError('after write')
    monkeypatch.setattr(registry,'_write',write_then_fail)
    with pytest.raises(registry.RegistryError):journal.execute(request.request_id)
    monkeypatch.setattr(registry,'_write',original)
    assert journal.get(request.request_id).status=='completed'
    remove=proposal('remove',info,request.request_id);journal.propose(remove)
    journal.set_policy('direct',0)
    with pytest.raises(journal.JournalError):journal.execute(remove.request_id)
    next_request=proposal('remove',info,request.request_id);journal.propose(next_request)
    monkeypatch.setattr(registry,'_write',lambda *args:(_ for _ in ()).throw(OSError('before write')))
    with pytest.raises(registry.RegistryError):journal.execute(next_request.request_id)
    monkeypatch.setattr(registry,'_write',original)
    assert journal.get(next_request.request_id).status=='uncertain'
    assert journal.execute(next_request.request_id).status=='uncertain'

def test_registry_and_agent_requests_are_excluded_from_backup(setup_generation,tmp_path,monkeypatch):
    from newsrs.backup_bundle import create_backup,restore_backup
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST',raising=False);monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',raising=False)
    manifest=copy_plugin(tmp_path);info=journal.inspect(str(manifest));data=proposal('add',info,path=str(manifest));journal.propose(data)
    archive=tmp_path/'fixture-backup.zip';create_backup(tmp_path,archive)
    with zipfile.ZipFile(archive) as source:
        assert journal.NAME not in source.namelist() and registry.REGISTRY not in source.namelist()
    restore_backup(archive,tmp_path/'restored-test')
    assert not (tmp_path/'restored-test'/journal.NAME).exists()

def test_approved_candidate_is_rechecked_before_execution(setup_generation,tmp_path,monkeypatch):
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST',raising=False);monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',raising=False)
    manifest=copy_plugin(tmp_path);info=journal.inspect(str(manifest));data=proposal('add',info,path=str(manifest))
    journal.propose(data);journal.approve(data.request_id)
    manifest.write_bytes(manifest.read_bytes()+b' ')
    with pytest.raises((journal.JournalError,registry.RegistryError)):journal.execute(data.request_id)
    assert registry.read_registry()['plugins']==[]
