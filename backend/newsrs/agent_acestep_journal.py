"""Private machine-local journal for proposed ACE-Step setting changes.

The main database and application backups intentionally exclude local runtime
paths. The journal uses the same inter-process lock as the setting itself.
It is not exposed through an API until approval and execution are implemented.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import stat
import tempfile
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from newsrs import acestep_settings
from newsrs.alert_history import timestamp

NAME = 'acestep-agent-requests.json'
MAX_BYTES = 1024 * 1024
MAX_REQUESTS = 100
MAX_PENDING = 25

class JournalError(Exception):
    pass

class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    root: str | None = Field(max_length=4096)
    expected_token: str | None = Field(pattern=r'^[0-9a-f]{64}$', min_length=64, max_length=64)
    expected_policy_revision: int = Field(ge=0, lt=2147483647)

    @field_validator('request_id')
    @classmethod
    def valid_id(cls, value):
        try:
            if str(UUID(value)) != value: raise ValueError
        except (TypeError, ValueError, AttributeError): raise ValueError('Invalid request ID') from None
        return value

    @field_validator('root')
    @classmethod
    def valid_root(cls, value):
        if value is not None:
            try: acestep_settings.clean_path(value)
            except acestep_settings.SettingsError: raise ValueError('Invalid path') from None
        return value

class Receipt(Proposal):
    status: Literal['pending', 'approved', 'applying', 'completed', 'uncertain', 'rejected']
    created_at: str
    resolved_at: str | None
    result_token: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$', min_length=64, max_length=64)

    @model_validator(mode='after')
    def coherent(self):
        if timestamp(self.created_at) != self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at) != self.resolved_at): raise ValueError('Invalid timestamp')
        if (self.status in ('pending','approved','applying')) != (self.resolved_at is None): raise ValueError('Invalid receipt')
        if (self.status == 'completed') != (self.result_token is not None): raise ValueError('Invalid result')
        if self.status == 'completed':
            payload={'version':3,'root':self.root,'change_id':self.request_id,'previous_token':self.expected_token}
            raw=(json.dumps(payload,ensure_ascii=False,separators=(',',':'))+'\n').encode()
            if self.result_token != sha256(raw).hexdigest(): raise ValueError('Invalid result token')
        return self

class Journal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    version: Literal[1] = 1
    policy_revision: int = Field(default=0, ge=0, le=2147483647)
    mode: Literal['review', 'direct'] = 'review'
    requests: list[Receipt] = Field(default_factory=list, max_length=MAX_REQUESTS)

    @model_validator(mode='after')
    def coherent(self):
        if self.policy_revision == 0 and self.mode != 'review': raise ValueError('Invalid default policy')
        if len({r.request_id for r in self.requests}) != len(self.requests): raise ValueError('Duplicate requests')
        if sum(r.status in ('pending','approved','applying') for r in self.requests) > MAX_PENDING: raise ValueError('Too many pending requests')
        if any(r.expected_policy_revision > self.policy_revision for r in self.requests): raise ValueError('Invalid policy revision')
        return self

def _now(): return timestamp(datetime.now(timezone.utc).isoformat())

def _load(directory):
    try: fd = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError: return Journal()
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > MAX_BYTES:
            raise JournalError('Journal is not a private regular file')
        data = bytearray()
        while len(data) <= MAX_BYTES:
            chunk = os.read(fd, min(65536, MAX_BYTES + 1 - len(data)))
            if not chunk: break
            data.extend(chunk)
        if len(data) > MAX_BYTES: raise JournalError('Journal too large')
        try: return Journal.model_validate_json(bytes(data))
        except ValueError: raise JournalError('Invalid journal') from None
    finally: os.close(fd)

def _store(root, directory, value):
    # Validate again after in-place edits before publishing.
    checked = Journal.model_validate(value.model_dump())
    raw = (json.dumps(checked.model_dump(), ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    if len(raw) > MAX_BYTES: raise JournalError('Journal too large')
    fd, name = tempfile.mkstemp(prefix='.acestep-agent-', dir=root)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(raw); out.flush(); os.fsync(out.fileno())
        os.replace(name, NAME, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try: os.unlink(name)
        except FileNotFoundError: pass

def read():
    with acestep_settings.locked() as (_, directory): return _load(directory)

def set_policy(mode, expected_revision):
    if mode not in ('review', 'direct') or type(expected_revision) is not int or not 0 <= expected_revision < 2147483647: raise JournalError('Invalid policy')
    with acestep_settings.locked() as (root, directory):
        journal = _load(directory)
        if journal.policy_revision != expected_revision: raise JournalError('Policy changed')
        if journal.mode != mode:
            journal.mode = mode; journal.policy_revision += 1
            _store(root, directory, journal)
        return journal.policy_revision, journal.mode

def propose(data):
    data = Proposal.model_validate(data)
    with acestep_settings.locked() as (root, directory):
        journal = _load(directory)
        old = next((r for r in journal.requests if r.request_id == data.request_id), None)
        if old is not None:
            if old.model_dump(include=set(Proposal.model_fields)) != data.model_dump(): raise JournalError('Request ID already used')
            os.fsync(directory)
            return old
        if journal.policy_revision != data.expected_policy_revision: raise JournalError('Policy changed')
        if len(journal.requests) >= MAX_REQUESTS or sum(r.status in ('pending','approved','applying') for r in journal.requests) >= MAX_PENDING: raise JournalError('Journal full')
        _, token = acestep_settings._read(directory)
        if token != data.expected_token: raise JournalError('Setting changed')
        receipt = Receipt(**data.model_dump(), status='pending', created_at=_now(), resolved_at=None)
        journal.requests.append(receipt); _store(root, directory, journal)
        return receipt

def reject(request_id):
    Proposal.valid_id(request_id)
    with acestep_settings.locked() as (root, directory):
        journal = _load(directory)
        receipt = next((r for r in journal.requests if r.request_id == request_id), None)
        if receipt is None: raise JournalError('Request not found')
        if receipt.status in ('pending','approved'):
            receipt.status = 'rejected'; receipt.resolved_at = _now(); _store(root, directory, journal)
        elif receipt.status == 'rejected': os.fsync(directory)
        else: raise JournalError('Request already executed')
        return receipt


def _lookup(journal, request_id):
    result=next((r for r in journal.requests if r.request_id==request_id),None)
    if result is None: raise JournalError('Request not found')
    return result


def _check_current(journal, receipt, directory, *, approval=False):
    if receipt.expected_policy_revision!=journal.policy_revision: raise JournalError('Policy changed')
    if approval:
        if journal.mode!='review' or receipt.status!='pending': raise JournalError('Request cannot be approved')
    elif not ((journal.mode=='review' and receipt.status=='approved') or (journal.mode=='direct' and receipt.status=='pending')):
        raise JournalError('Request cannot be executed')
    if acestep_settings._read(directory)[1]!=receipt.expected_token: raise JournalError('Setting changed')


def approve(request_id):
    Proposal.valid_id(request_id)
    with acestep_settings.locked() as (root,directory):
        journal=_load(directory);receipt=_lookup(journal,request_id)
        if receipt.status=='approved': os.fsync(directory);return receipt
        _check_current(journal,receipt,directory,approval=True)
        receipt.status='approved';_store(root,directory,journal);return receipt


def _reconcile(root,directory,journal,receipt):
    current,token,change_id,prior=acestep_settings._read(directory,with_change_id=True)
    if change_id==receipt.request_id and current==receipt.root and prior==receipt.expected_token:
        os.fsync(directory)
        receipt.status='completed';receipt.result_token=token
    else:
        receipt.status='uncertain'
    receipt.resolved_at=_now();_store(root,directory,journal);return receipt


def get(request_id):
    Proposal.valid_id(request_id)
    with acestep_settings.locked() as (root,directory):
        journal=_load(directory);receipt=_lookup(journal,request_id)
        if receipt.status=='applying': return _reconcile(root,directory,journal,receipt)
        return receipt


def execute(request_id, verify):
    """Verify then apply once; verify(path) yields a final validation callable.

    Caller must supply verification from the process whose runtime is changed.
    A crash in the commit window is reconciled only when the setting still
    contains this exact request; otherwise the result remains uncertain.
    """
    Proposal.valid_id(request_id)
    with acestep_settings.locked() as (root,directory):
        journal=_load(directory);receipt=_lookup(journal,request_id)
        if receipt.status=='applying': return _reconcile(root,directory,journal,receipt)
        if receipt.status in ('completed','uncertain'): return receipt
        _check_current(journal,receipt,directory)
        path=receipt.root
    with verify(path) as check:
        with acestep_settings.locked() as (root,directory):
            journal=_load(directory);receipt=_lookup(journal,request_id)
            if receipt.status=='applying': return _reconcile(root,directory,journal,receipt)
            if receipt.status in ('completed','uncertain'): return receipt
            _check_current(journal,receipt,directory)
            check()
            receipt.status='applying';_store(root,directory,journal)
            _,token=acestep_settings._save_locked(root,directory,receipt.root,receipt.expected_token,receipt.request_id)
            receipt.status='completed';receipt.result_token=token;receipt.resolved_at=_now()
            _store(root,directory,journal);return receipt
