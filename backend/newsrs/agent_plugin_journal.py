"""Reviewable, recoverable changes to the local text-plugin registry."""
import json
import os
import stat
import tempfile
import time
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from newsrs import plugin_registry as registry
from newsrs.music_styles import canonical_id

NAME='.newsrs-agent-plugin-requests.json'
MAX_BYTES=1024*1024
MAX_REQUESTS=100
MAX_PENDING=25

class JournalError(Exception):pass

def _optional_id(value):return canonical_id(value) if value is not None else None

class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    action:Literal['add','update','set_enabled','remove']
    plugin_id:str=Field(pattern=r'^[a-z][a-z0-9-]{1,62}$')
    path:str|None=Field(max_length=4096)
    version:str|None=Field(pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$',max_length=64)
    manifest_sha256:str|None=Field(pattern=r'^[0-9a-f]{64}$')
    enabled:bool|None
    expected_revision:str|None
    expected_policy_revision:int=Field(ge=0,lt=2147483647)
    _id=field_validator('request_id')(canonical_id)
    _revision=field_validator('expected_revision')(_optional_id)
    @model_validator(mode='after')
    def coherent(self):
        if self.request_id==self.expected_revision:raise ValueError('Request ID already used')
        if self.action in ('add','update'):
            if not registry._valid_path(self.path) or self.version is None or self.manifest_sha256 is None or self.enabled is not None:raise ValueError('Invalid candidate')
        elif self.path is not None or self.version is not None or self.manifest_sha256 is not None or (self.action=='set_enabled')!=(self.enabled is not None):
            raise ValueError('Invalid operation')
        return self

class Receipt(Proposal):
    status:Literal['pending','approved','applying','completed','uncertain','rejected']
    created_at:float=Field(ge=0,allow_inf_nan=False)
    resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    result_revision:str|None
    _result=field_validator('result_revision')(_optional_id)
    @model_validator(mode='after')
    def coherent_receipt(self):
        if (self.resolved_at is None)!=(self.status in ('pending','approved','applying')) or (self.resolved_at is not None and self.resolved_at<self.created_at):raise ValueError('Invalid resolution')
        if (self.result_revision is not None)!=(self.status=='completed') or (self.result_revision is not None and self.result_revision!=self.request_id):raise ValueError('Invalid result')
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
        if sum(r.status in ('pending','approved','applying') for r in self.requests)>MAX_PENDING:raise ValueError('Too many open requests')
        if any(r.expected_policy_revision>self.policy_revision for r in self.requests):raise ValueError('Future policy')
        return self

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
    checked=Journal.model_validate(journal.model_dump())
    raw=(json.dumps(checked.model_dump(),ensure_ascii=False,separators=(',',':'))+'\n').encode()
    if len(raw)>MAX_BYTES:raise JournalError('Journal too large')
    fd,name=tempfile.mkstemp(prefix='.newsrs-agent-plugin-',dir=root)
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

def _input(data):
    shared={'plugin_id':data.plugin_id,'expected_revision':data.expected_revision,'confirmed':True}
    if data.action in ('add','update'):
        return registry.AddInput(**shared,path=data.path,version=data.version,manifest_sha256=data.manifest_sha256)
    if data.action=='set_enabled':return registry.EnableInput(**shared,enabled=data.enabled)
    return registry.RemoveInput(**shared)

def _check_candidate(data,state):
    existing=next((item for item in state['plugins'] if item['plugin_id']==data.plugin_id),None)
    if data.action in ('add','update'):
        manifest,digest,_=registry.inspect(data.path)
        if (manifest.plugin_id,manifest.version,digest)!=(data.plugin_id,data.version,data.manifest_sha256):raise JournalError('Candidate changed')
        if (data.action=='add')==(existing is not None):raise JournalError('Plugin state changed')
    else:
        if existing is None:raise JournalError('Plugin missing')
        if data.action=='set_enabled' and data.enabled:
            manifest,digest,_=registry.inspect(existing['path'])
            if (manifest.plugin_id,manifest.version,digest)!=(existing['plugin_id'],existing['version'],existing['manifest_sha256']):raise JournalError('Candidate changed')

def context():
    root=registry._root()
    with registry._locked(root) as parent:
        state=registry._read_at(parent);journal=_load(parent)
        _,invalid=registry.managed_plugins(state)
        return {'revision':state['revision'],'policy_revision':journal.policy_revision,'mode':journal.mode,
                'plugins':[{**x,'enabled':x.get('enabled',True),'available':x['plugin_id'] not in invalid} for x in state['plugins']]}

def inspect(path):
    manifest,digest,_=registry.inspect(path)
    return registry._info(manifest,digest)

def read():
    root=registry._root()
    with registry._locked(root) as parent:return _load(parent)

def set_policy(mode,expected_revision):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0<=expected_revision<2147483647:raise JournalError('Invalid policy')
    root=registry._root()
    with registry._locked(root) as parent:
        journal=_load(parent)
        if journal.policy_revision!=expected_revision:raise JournalError('Policy changed')
        if journal.mode!=mode:journal.mode=mode;journal.policy_revision+=1;_store(root,parent,journal)
        return {'mode':journal.mode,'revision':journal.policy_revision}

def _check(root,parent,journal,receipt,approval=False):
    if receipt.expected_policy_revision!=journal.policy_revision:raise JournalError('Policy changed')
    if approval:
        if journal.mode!='review' or receipt.status!='pending':raise JournalError('Cannot approve')
    elif not ((journal.mode=='review' and receipt.status=='approved') or (journal.mode=='direct' and receipt.status=='pending')):raise JournalError('Cannot execute')
    state=registry._read_at(parent)
    if state['revision']!=receipt.expected_revision:raise JournalError('Registry changed')
    _check_candidate(receipt,state)

def propose(data):
    data=Proposal.model_validate(data);root=registry._root()
    with registry._locked(root) as parent:
        journal=_load(parent);old=next((r for r in journal.requests if r.request_id==data.request_id),None)
        if old:
            if old.model_dump(include=set(Proposal.model_fields))!=data.model_dump():raise JournalError('Request ID already used')
            os.fsync(parent);return old
        state=registry._read_at(parent)
        if journal.policy_revision!=data.expected_policy_revision or state['revision']!=data.expected_revision:raise JournalError('Registry changed')
        if len(journal.requests)>=MAX_REQUESTS or sum(r.status in ('pending','approved','applying') for r in journal.requests)>=MAX_PENDING:raise JournalError('Journal full')
        _check_candidate(data,state)
        receipt=Receipt(**data.model_dump(),status='pending',created_at=time.time(),resolved_at=None,result_revision=None)
        journal.requests.append(receipt);_store(root,parent,journal);return receipt

def approve(identifier):
    root=registry._root()
    with registry._locked(root) as parent:
        journal=_load(parent);receipt=_find(journal,identifier)
        if receipt.status=='approved':os.fsync(parent);return receipt
        _check(root,parent,journal,receipt,approval=True);receipt.status='approved';_store(root,parent,journal);return receipt

def reject(identifier):
    root=registry._root()
    with registry._locked(root) as parent:
        journal=_load(parent);receipt=_find(journal,identifier)
        if receipt.status in ('pending','approved'):
            receipt.status='rejected';receipt.resolved_at=max(time.time(),receipt.created_at);_store(root,parent,journal)
        elif receipt.status=='rejected':os.fsync(parent)
        else:raise JournalError('Already executed')
        return receipt

def _reconcile(root,parent,journal,receipt):
    state=registry._read_at(parent)
    if state['revision']==receipt.request_id:
        os.fsync(parent);receipt.status='completed';receipt.result_revision=receipt.request_id
    else:receipt.status='uncertain'
    receipt.resolved_at=max(time.time(),receipt.created_at);_store(root,parent,journal);return receipt

def get(identifier):
    root=registry._root()
    with registry._locked(root) as parent:
        journal=_load(parent);receipt=_find(journal,identifier)
        return _reconcile(root,parent,journal,receipt) if receipt.status=='applying' else receipt

def execute(identifier):
    root=registry._root()
    with registry._locked(root) as parent:
        journal=_load(parent);receipt=_find(journal,identifier)
        if receipt.status=='applying':return _reconcile(root,parent,journal,receipt)
        if receipt.status in ('completed','uncertain'):return receipt
        _check(root,parent,journal,receipt)
        receipt.status='applying';_store(root,parent,journal)
        registry.change(receipt.action,_input(receipt),request_id=receipt.request_id,locked_parent=parent)
        receipt.status='completed';receipt.result_revision=receipt.request_id;receipt.resolved_at=max(time.time(),receipt.created_at)
        _store(root,parent,journal);return receipt
