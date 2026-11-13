"""Reviewable starts and conservative observations of local model transfers."""
from contextlib import contextmanager
import json
import os
import stat
import sys
import tempfile
import time
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from newsrs import model_catalog,models_api,model_downloads
from newsrs.db import default_database_path
from newsrs.music_styles import canonical_id

NAME='.newsrs-agent-model-transfer.json'
LOCK='.newsrs-agent-model-transfer.lock'
MAX_BYTES=1024*1024
MAX_REQUESTS=100
MAX_PENDING=25
Model=Literal['yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k']

class JournalError(Exception):pass

class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    operation:Literal['download','import']
    model:Model
    repository_revision:str=Field(pattern=r'^[0-9a-f]{40}$')
    model_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    total_bytes:int=Field(ge=1,le=2**53-1)
    expected_policy_revision:int=Field(ge=0,lt=2147483647)
    _id=field_validator('request_id')(canonical_id)

class Receipt(Proposal):
    status:Literal['pending','approved','starting','running','completed','failed','cancelled','uncertain','rejected']
    created_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False)
    resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    cancel_requested:bool=False
    @model_validator(mode='after')
    def coherent(self):
        if (self.started_at is not None)!=(self.status in ('starting','running','completed','failed','cancelled','uncertain')):raise ValueError('Invalid start')
        if (self.resolved_at is not None)!=(self.status in ('completed','failed','cancelled','uncertain','rejected')):raise ValueError('Invalid resolution')
        if self.started_at is not None and self.started_at<self.created_at:raise ValueError('Invalid time')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Invalid time')
        if self.cancel_requested and self.started_at is None:raise ValueError('Invalid cancellation')
        return self

class Journal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    version:Literal[1]=1
    policy_revision:int=Field(default=0,ge=0,le=2147483647)
    mode:Literal['review','direct']='review'
    requests:list[Receipt]=Field(default_factory=list,max_length=MAX_REQUESTS)
    @model_validator(mode='after')
    def coherent(self):
        if self.policy_revision==0 and self.mode!='review':raise ValueError('Invalid policy')
        if len({r.request_id for r in self.requests})!=len(self.requests):raise ValueError('Duplicate requests')
        if sum(r.status in ('pending','approved','starting','running') for r in self.requests)>MAX_PENDING:raise ValueError('Too many open requests')
        if sum(r.status in ('starting','running') for r in self.requests)>1:raise ValueError('Multiple running requests')
        if any(r.expected_policy_revision>self.policy_revision for r in self.requests):raise ValueError('Future policy')
        return self

@contextmanager
def _locked():
    if not sys.platform.startswith('linux'):raise JournalError('Unsupported system')
    import fcntl
    root=default_database_path().parent.absolute()
    parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        info=os.fstat(parent)
        if info.st_uid!=os.getuid() or info.st_mode & 0o077:raise JournalError('Unsafe root')
        fd=os.open(LOCK,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=parent)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink!=1:raise JournalError('Unsafe lock')
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise JournalError('Busy') from None
            yield root,parent
        finally:os.close(fd)
    finally:os.close(parent)

def _load(parent):
    try:fd=os.open(NAME,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
    except FileNotFoundError:return Journal()
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink!=1 or info.st_size>MAX_BYTES:raise JournalError('Unsafe journal')
        raw=bytearray()
        while len(raw)<=MAX_BYTES:
            part=os.read(fd,min(65536,MAX_BYTES+1-len(raw)))
            if not part:break
            raw.extend(part)
        if len(raw)>MAX_BYTES:raise JournalError('Journal too large')
        try:return Journal.model_validate_json(bytes(raw))
        except ValueError:raise JournalError('Invalid journal') from None
    finally:os.close(fd)

def _store(root,parent,journal):
    checked=Journal.model_validate(journal.model_dump());raw=(json.dumps(checked.model_dump(),separators=(',',':'))+'\n').encode()
    if len(raw)>MAX_BYTES:raise JournalError('Journal too large')
    fd,name=tempfile.mkstemp(prefix='.newsrs-model-agent-',dir=root)
    try:
        with os.fdopen(fd,'wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
        os.replace(name,NAME,dst_dir_fd=parent);os.fsync(parent)
    finally:
        try:os.unlink(name)
        except FileNotFoundError:pass

def _find(journal,identifier):
    canonical_id(identifier);result=next((r for r in journal.requests if r.request_id==identifier),None)
    if result is None:raise JournalError('Missing request')
    return result

def _check_metadata(data,session):
    files=model_catalog.files_for_model(data.model)
    if (data.repository_revision!=model_catalog.REVISION or data.model_sha256!=files[0].sha256 or
        data.total_bytes!=sum(item.size for item in files) or not model_catalog.license_acknowledged(session)):
        raise JournalError('Model or license changed')

def context(session):
    with _locked() as (_,parent):
        journal=_load(parent)
        return {'policy_revision':journal.policy_revision,'mode':journal.mode,'license_acknowledged':model_catalog.license_acknowledged(session),
                'repository':model_catalog.REPOSITORY,'repository_revision':model_catalog.REVISION,
                'variants':[{'model':key,'model_sha256':file.sha256,'total_bytes':sum(item.size for item in model_catalog.files_for_model(key))} for key,file in model_catalog.MODEL_IDS.items()]}

def read():
    with _locked() as (_,parent):return _load(parent)

def set_policy(mode,expected_revision):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0<=expected_revision<2147483647:raise JournalError('Invalid policy')
    with _locked() as (root,parent):
        journal=_load(parent)
        if journal.policy_revision!=expected_revision:raise JournalError('Policy changed')
        if journal.mode!=mode:journal.mode=mode;journal.policy_revision+=1;_store(root,parent,journal)
        return {'mode':journal.mode,'revision':journal.policy_revision}

def _check(journal,receipt,session,approval=False):
    if receipt.expected_policy_revision!=journal.policy_revision:raise JournalError('Policy changed')
    if approval:
        if journal.mode!='review' or receipt.status!='pending':raise JournalError('Cannot approve')
    elif not ((journal.mode=='review' and receipt.status=='approved') or (journal.mode=='direct' and receipt.status=='pending')):raise JournalError('Cannot execute')
    _check_metadata(receipt,session)

def propose(data,session):
    data=Proposal.model_validate(data)
    with _locked() as (root,parent):
        journal=_load(parent);old=next((r for r in journal.requests if r.request_id==data.request_id),None)
        if old:
            if old.model_dump(include=set(Proposal.model_fields))!=data.model_dump():raise JournalError('Request ID already used')
            os.fsync(parent);return old
        if journal.policy_revision!=data.expected_policy_revision:raise JournalError('Policy changed')
        if len(journal.requests)>=MAX_REQUESTS or sum(r.status in ('pending','approved','starting','running') for r in journal.requests)>=MAX_PENDING:raise JournalError('Journal full')
        _check_metadata(data,session)
        receipt=Receipt(**data.model_dump(),status='pending',created_at=time.time(),started_at=None,resolved_at=None)
        journal.requests.append(receipt);_store(root,parent,journal);return receipt

def approve(identifier,session):
    with _locked() as (root,parent):
        journal=_load(parent);receipt=_find(journal,identifier)
        if receipt.status=='approved':os.fsync(parent);return receipt
        _check(journal,receipt,session,approval=True);receipt.status='approved';_store(root,parent,journal);return receipt

def reject(identifier):
    with _locked() as (root,parent):
        journal=_load(parent);receipt=_find(journal,identifier)
        if receipt.status in ('pending','approved'):
            receipt.status='rejected';receipt.resolved_at=max(time.time(),receipt.created_at);_store(root,parent,journal)
        elif receipt.status=='rejected':os.fsync(parent)
        else:raise JournalError('Already started')
        return receipt

def _observe(root,parent,journal,receipt):
    if receipt.status not in ('starting','running'):return receipt
    observation=model_downloads.manager.agent_status()
    if (observation['request_id'],observation['operation'],observation['model'])!=(receipt.request_id,receipt.operation,receipt.model):
        receipt.status='uncertain'
    elif observation['running']:
        if receipt.status=='starting':receipt.status='running';_store(root,parent,journal)
        return receipt
    else:
        receipt.status={'complete':'completed','failed':'failed','cancelled':'cancelled'}.get(observation['state'],'uncertain')
    receipt.resolved_at=max(time.time(),receipt.started_at);_store(root,parent,journal);return receipt

def get(identifier):
    with _locked() as (root,parent):
        journal=_load(parent);return _observe(root,parent,journal,_find(journal,identifier))

def cancel(identifier):
    with _locked() as (root,parent):
        journal=_load(parent);receipt=_observe(root,parent,journal,_find(journal,identifier))
        if receipt.status in ('completed','failed','cancelled','uncertain'):return receipt
        if receipt.status not in ('starting','running'):raise JournalError('Transfer has not started')
        if not receipt.cancel_requested:
            receipt.cancel_requested=True;_store(root,parent,journal)
        # The identity and signal are checked together under the manager lock.
        # A repeated call can safely signal the same transfer after a lost reply.
        model_downloads.manager.cancel_agent(receipt.request_id,receipt.operation,receipt.model)
        return _observe(root,parent,journal,receipt)

def execute(identifier,session):
    with _locked() as (root,parent):
        journal=_load(parent);receipt=_find(journal,identifier)
        if receipt.status in ('starting','running'):return _observe(root,parent,journal,receipt)
        if receipt.status in ('completed','failed','cancelled','uncertain'):return receipt
        _check(journal,receipt,session)
        if any(r.status in ('starting','running') and r.request_id!=identifier for r in journal.requests):raise JournalError('Another request is active')
        receipt.status='starting';receipt.started_at=max(time.time(),receipt.created_at);_store(root,parent,journal)
        try:model_downloads.manager.start(receipt.operation,receipt.model,request_id=receipt.request_id)
        except Exception:
            receipt.status='uncertain';receipt.resolved_at=max(time.time(),receipt.started_at);_store(root,parent,journal);return receipt
        receipt.status='running';_store(root,parent,journal)
        return _observe(root,parent,journal,receipt)
