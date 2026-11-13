from threading import Event, Thread

import pytest
from fastapi import HTTPException

from newsrs import agent_provider_credential_context as context
from newsrs.credential_store import CredentialStore
from newsrs.provider_credentials import CredentialInput, save_credential
from fastapi import Response


class MemoryKeyring:
    def __init__(self): self.values = {}
    def get_password(self, service, username): return self.values.get((service,username))
    def set_password(self, service, username, password): self.values[(service,username)] = password
    def delete_password(self, service, username): self.values.pop((service,username))


def test_opaque_context_changes_with_key_provider_and_process_secret(monkeypatch):
    backend = MemoryKeyring()
    monkeypatch.setattr(CredentialStore,'system',classmethod(lambda cls:cls(backend)))
    absent = context.snapshot('openai')
    assert absent.state == 'absent' and len(absent.identity) == 64
    secret = 'synthetic-key-NEVER-REAL'
    save_credential('openai',CredentialInput(key=secret),Response())
    present = context.snapshot('openai')
    assert present.state == 'present' and present.identity != absent.identity
    assert secret not in present.model_dump_json() and secret not in repr(present)
    save_credential('anthropic',CredentialInput(key=secret),Response())
    assert context.snapshot('anthropic').identity != present.identity
    monkeypatch.setattr(context,'_identity_key',b'different-test-process-key')
    assert context.snapshot('openai').identity != present.identity
    save_credential('openai',CredentialInput(key='synthetic-replacement'),Response())
    assert context.snapshot('openai').identity != present.identity


def test_observation_and_normal_write_share_provider_lock(monkeypatch):
    backend = MemoryKeyring(); entered=Event(); release=Event()
    def blocking_get(service,username):
        entered.set()
        if not release.wait(5): raise RuntimeError('Timed out')
        return None
    backend.get_password = blocking_get
    monkeypatch.setattr(CredentialStore,'system',classmethod(lambda cls:cls(backend)))
    output=[]
    worker=Thread(target=lambda:output.append(context.snapshot('openai')))
    worker.start()
    try:
        assert entered.wait(5)
        with pytest.raises(HTTPException) as error:
            save_credential('openai',CredentialInput(key='synthetic-key'),Response())
        assert error.value.status_code == 409
    finally:
        release.set(); worker.join(timeout=5)
    assert not worker.is_alive() and output[0].state == 'absent'


def test_guarded_key_change_checks_current_identity_and_never_returns_secret(monkeypatch):
    backend=MemoryKeyring()
    monkeypatch.setattr(CredentialStore,'system',classmethod(lambda cls:cls(backend)))
    initial=context.snapshot('openai')
    assert context.apply_if_current('openai',initial.identity,'save','synthetic-first') == 'saved'
    assert context.apply_if_current('openai',initial.identity,'delete') == 'stale'
    first=context.snapshot('openai')
    save_credential('openai',CredentialInput(key='synthetic-other'),Response())
    assert context.apply_if_current('openai',first.identity,'save','synthetic-next') == 'stale'
    assert CredentialStore.system().get('openai') == 'synthetic-other'
    save_credential('openai',CredentialInput(key='synthetic-first'),Response())
    assert context.apply_if_current('openai',first.identity,'delete') == 'stale'
    current=context.snapshot('openai')
    assert context.apply_if_current('openai',current.identity,'delete') == 'deleted'
    absent=context.snapshot('openai')
    assert context.apply_if_current('openai',absent.identity,'delete') == 'absent'
    with pytest.raises(ValueError) as error:
        context.apply_if_current('openai',absent.identity,'save','invalid secret with spaces')
    assert 'invalid secret' not in str(error.value)


def test_forked_process_gets_a_new_identity_key():
    import os
    if not hasattr(os,'fork'): pytest.skip('No fork on this platform')
    before = context._identity('openai','synthetic')
    reader,writer = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(reader)
        os.write(writer,context._identity('openai','synthetic').encode('ascii'))
        os.close(writer); os._exit(0)
    os.close(writer)
    try: child = os.read(reader,64).decode('ascii')
    finally: os.close(reader)
    _,status = os.waitpid(pid,0)
    assert os.waitstatus_to_exitcode(status) == 0 and len(child) == 64 and child != before
