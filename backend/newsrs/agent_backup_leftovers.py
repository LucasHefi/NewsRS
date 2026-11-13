"""Bounded, read-only view of marked backup verification leftovers."""
import sys
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from newsrs import backup_verify_cleanup as cleanup
from newsrs.backup_bundle import BackupError

class Item(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:str=Field(pattern=r'^\.newsrs-verify-[a-z0-9_]{8}$')
    state:Literal['ready','manual']
    token:str|None=Field(pattern=r'^[a-f0-9]{32}$')
    bytes:int|None=Field(ge=0,le=2**53-1)
    revision:str|None=Field(pattern=r'^[a-f0-9]{64}$')
    @model_validator(mode='after')
    def coherent(self):
        if (self.state=='ready') != all(x is not None for x in (self.token,self.bytes,self.revision)) or (self.state=='manual' and any(x is not None for x in (self.token,self.bytes,self.revision))):
            raise ValueError('Invalid cleanup candidate')
        return self

class Page(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    items:list[Item]=Field(max_length=cleanup.PAGE_SIZE)
    offset:int=Field(ge=0,le=100000)
    next_offset:int|None=Field(ge=0,le=100020)
    @model_validator(mode='after')
    def coherent(self):
        names=[item.name for item in self.items]
        if names!=sorted(set(names)) or (self.next_offset is not None and (self.next_offset!=self.offset+cleanup.PAGE_SIZE or len(names)!=cleanup.PAGE_SIZE)):
            raise ValueError('Invalid cleanup page')
        return self

def list_candidates(offset:int)->Page:
    if not sys.platform.startswith('linux'):raise HTTPException(501,'Agentní kontrola dočasných kopií je dostupná pouze v Linuxu.')
    from newsrs.backup_api import _directory
    try:return Page.model_validate(cleanup.list_candidates(_directory('backups'),offset))
    except cleanup.Busy:raise HTTPException(409,'Kontrola zálohy nebo úklid právě probíhá.') from None
    except (OSError,BackupError,cleanup.Unsafe,ValueError):raise HTTPException(409,'Dočasné složky nelze bezpečně zkontrolovat.') from None
