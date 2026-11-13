"""Private, interprocess journal for changes to the next-launch dataset."""
import json
import os
import stat
import sys
import tempfile
import time
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from newsrs import dataset_selection as selection
from newsrs.db import default_database_path
from newsrs.music_styles import canonical_id

NAME = '.newsrs-agent-dataset-requests.json'
MAX_BYTES = 1024 * 1024
MAX_REQUESTS = 100
MAX_PENDING = 25

class JournalError(Exception): pass

def _relative(value):
    if not selection._valid_relative(value): raise ValueError('Invalid dataset')
    return value

def _optional_id(value):
    return canonical_id(value) if value is not None else None

class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    target: str = Field(max_length=36)
    expected_active: str = Field(max_length=1024)
    expected_next: str = Field(max_length=1024)
    expected_revision: str | None
    expected_policy_revision: int = Field(ge=0, lt=2147483647)
    _id = field_validator('request_id')(canonical_id)
    _revision = field_validator('expected_revision')(_optional_id)
    _active = field_validator('expected_active', 'expected_next')(_relative)
    @field_validator('target')
    @classmethod
    def valid_target(cls, value):
        return value if value in ('original', 'current') else canonical_id(value)
    @model_validator(mode='after')
    def distinct(self):
        if self.expected_revision == self.request_id: raise ValueError('Request ID already used as revision')
        if not selection._valid_relative(self.result_relative()): raise ValueError('Dataset nesting limit')
        return self
    def result_relative(self):
        return '' if self.target == 'original' else self.expected_active if self.target == 'current' else '/'.join(filter(None, (self.expected_active, 'restores', self.target)))

class Receipt(Proposal):
    status: Literal['pending','approved','applying','completed','uncertain','rejected']
    created_at: float = Field(ge=0, allow_inf_nan=False)
    resolved_at: float | None = Field(ge=0, allow_inf_nan=False)
    result_revision: str | None
    _result = field_validator('result_revision')(_optional_id)
    @model_validator(mode='after')
    def coherent(self):
        if (self.resolved_at is None) != (self.status in ('pending','approved','applying')): raise ValueError('Invalid resolution')
        if self.resolved_at is not None and self.resolved_at < self.created_at: raise ValueError('Invalid time')
        if (self.result_revision is not None) != (self.status == 'completed'): raise ValueError('Invalid result')
        if self.result_revision is not None and self.result_revision != self.request_id: raise ValueError('Invalid result revision')
        return self

class Journal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    version: Literal[1] = 1
    policy_revision: int = Field(default=0, ge=0, le=2147483647)
    mode: Literal['review','direct'] = 'review'
    requests: list[Receipt] = Field(default_factory=list, max_length=MAX_REQUESTS)
    @model_validator(mode='after')
    def coherent(self):
        if self.policy_revision == 0 and self.mode != 'review': raise ValueError('Invalid default')
        if len({r.request_id for r in self.requests}) != len(self.requests): raise ValueError('Duplicate IDs')
        if sum(r.status in ('pending','approved','applying') for r in self.requests) > MAX_PENDING: raise ValueError('Too many requests')
        if any(r.expected_policy_revision > self.policy_revision for r in self.requests): raise ValueError('Future policy')
        return self

def _load(directory):
    try: fd = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError: return Journal()
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink!=1 or info.st_size>MAX_BYTES: raise JournalError('Unsafe journal')
        data=bytearray()
        while len(data)<=MAX_BYTES:
            chunk=os.read(fd,min(65536,MAX_BYTES+1-len(data)))
            if not chunk: break
            data.extend(chunk)
        if len(data)>MAX_BYTES: raise JournalError('Journal too large')
        try:return Journal.model_validate_json(bytes(data))
        except ValueError:raise JournalError('Invalid journal') from None
    finally:os.close(fd)

def _store(root,directory,journal):
    checked=Journal.model_validate(journal.model_dump())
    raw=(json.dumps(checked.model_dump(),ensure_ascii=False,separators=(',',':'))+'\n').encode()
    if len(raw)>MAX_BYTES:raise JournalError('Journal too large')
    fd,name=tempfile.mkstemp(prefix='.newsrs-agent-dataset-',dir=root)
    try:
        with os.fdopen(fd,'wb') as output:output.write(raw);output.flush();os.fsync(output.fileno())
        os.replace(name,NAME,dst_dir_fd=directory);os.fsync(directory)
    finally:
        try:os.unlink(name)
        except FileNotFoundError:pass

def _open():
    if not sys.platform.startswith('linux') or os.environ.get('NEWSRS_DATASET_SWITCH_LAUNCHER')!='1':raise JournalError('Unsupported launcher')
    return selection._base()

def _current(base,directory):
    active=default_database_path().parent.absolute().relative_to(base).as_posix()
    if active=='.':active=''
    _relative(active)
    state=selection._read(directory)
    return active,state['relative'],state['revision']

def _lookup(journal,identifier):
    canonical_id(identifier)
    value=next((item for item in journal.requests if item.request_id==identifier),None)
    if value is None:raise JournalError('Missing request')
    return value

def context():
    root=_open()
    with selection._locked(root) as directory:
        journal=_load(directory);active,nxt,revision=_current(root,directory)
        return {'active':active,'next':nxt,'revision':revision,'policy_revision':journal.policy_revision,'mode':journal.mode}

def read():
    root=_open()
    with selection._locked(root) as directory:return _load(directory)

def set_policy(mode,expected_revision):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0<=expected_revision<2147483647:raise JournalError('Invalid policy')
    root=_open()
    with selection._locked(root) as directory:
        journal=_load(directory)
        if journal.policy_revision!=expected_revision:raise JournalError('Policy changed')
        if journal.mode!=mode:
            journal.mode=mode;journal.policy_revision+=1;_store(root,directory,journal)
        return {'mode':journal.mode,'revision':journal.policy_revision}

def _check(root,directory,journal,receipt,approval=False):
    if journal.policy_revision!=receipt.expected_policy_revision:raise JournalError('Policy changed')
    if approval:
        if journal.mode!='review' or receipt.status!='pending':raise JournalError('Cannot approve')
    elif not ((journal.mode=='review' and receipt.status=='approved') or (journal.mode=='direct' and receipt.status=='pending')):raise JournalError('Cannot execute')
    if _current(root,directory)!=(receipt.expected_active,receipt.expected_next,receipt.expected_revision):raise JournalError('Selection changed')
    selection._verify_dataset(root,receipt.result_relative())

def propose(data):
    data=Proposal.model_validate(data);root=_open()
    with selection._locked(root) as directory:
        journal=_load(directory);old=next((r for r in journal.requests if r.request_id==data.request_id),None)
        if old:
            if old.model_dump(include=set(Proposal.model_fields))!=data.model_dump():raise JournalError('Request ID already used')
            os.fsync(directory);return old
        if journal.policy_revision!=data.expected_policy_revision or _current(root,directory)!=(data.expected_active,data.expected_next,data.expected_revision):raise JournalError('Selection changed')
        if len(journal.requests)>=MAX_REQUESTS or sum(r.status in ('pending','approved','applying') for r in journal.requests)>=MAX_PENDING:raise JournalError('Journal full')
        selection._verify_dataset(root,data.result_relative())
        receipt=Receipt(**data.model_dump(),status='pending',created_at=time.time(),resolved_at=None,result_revision=None)
        journal.requests.append(receipt);_store(root,directory,journal);return receipt

def approve(identifier):
    root=_open()
    with selection._locked(root) as directory:
        journal=_load(directory);receipt=_lookup(journal,identifier)
        if receipt.status=='approved':os.fsync(directory);return receipt
        _check(root,directory,journal,receipt,approval=True)
        receipt.status='approved';_store(root,directory,journal);return receipt

def reject(identifier):
    root=_open()
    with selection._locked(root) as directory:
        journal=_load(directory);receipt=_lookup(journal,identifier)
        if receipt.status in ('pending','approved'):
            receipt.status='rejected';receipt.resolved_at=max(time.time(),receipt.created_at);_store(root,directory,journal)
        elif receipt.status=='rejected':os.fsync(directory)
        else:raise JournalError('Already executed')
        return receipt

def _reconcile(root,directory,journal,receipt):
    state=selection._read(directory)
    if state['revision']==receipt.request_id and state['relative']==receipt.result_relative():
        os.fsync(directory);receipt.status='completed';receipt.result_revision=receipt.request_id
    else:receipt.status='uncertain'
    receipt.resolved_at=max(time.time(),receipt.created_at);_store(root,directory,journal);return receipt

def get(identifier):
    root=_open()
    with selection._locked(root) as directory:
        journal=_load(directory);receipt=_lookup(journal,identifier)
        return _reconcile(root,directory,journal,receipt) if receipt.status=='applying' else receipt

def execute(identifier):
    root=_open()
    with selection._locked(root) as directory:
        journal=_load(directory);receipt=_lookup(journal,identifier)
        if receipt.status=='applying':return _reconcile(root,directory,journal,receipt)
        if receipt.status in ('completed','uncertain'):return receipt
        _check(root,directory,journal,receipt)
        receipt.status='applying';_store(root,directory,journal)
        selection._write(root,{'relative':receipt.result_relative(),'revision':receipt.request_id})
        receipt.status='completed';receipt.result_revision=receipt.request_id;receipt.resolved_at=max(time.time(),receipt.created_at)
        _store(root,directory,journal);return receipt
