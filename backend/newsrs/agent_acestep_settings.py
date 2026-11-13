"""Read the machine-local saved ACE-Step choice with a dedicated scope.

The agent process cannot establish the environment override of the UI or of
an external worker. This is only the saved choice, not the effective runtime.
"""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from newsrs import acestep_settings

class SavedSettings(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    source:Literal['saved','none']
    root:str|None=Field(max_length=4096)
    token:str|None=Field(pattern=r'^[0-9a-f]{64}$')
    effective_runtime_known:Literal[False]=False

    @field_validator('root')
    @classmethod
    def valid_path(cls,value):
        if value is not None:
            try:acestep_settings.clean_path(value)
            except acestep_settings.SettingsError:raise ValueError('Neplatná cesta.') from None
        return value

    @model_validator(mode='after')
    def consistent(self):
        if (self.source=='saved') != (self.root is not None):raise ValueError('Neplatný stav.')
        if self.root is not None and self.token is None:raise ValueError('Chybí verze.')
        return self

def read():
    try:root,token=acestep_settings.read()
    except acestep_settings.SettingsError:raise HTTPException(409,'Uložené nastavení ACE-Step není dostupné.') from None
    return SavedSettings(source='saved' if root is not None else 'none',root=root,token=token)
