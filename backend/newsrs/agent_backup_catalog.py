"""Scoped metadata only; listing an archive does not verify its contents."""
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from newsrs.music_styles import canonical_id


class Archive(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: str
    size: int = Field(ge=0, le=2**53-1)
    modified: float = Field(ge=0, le=2**53-1)
    _canonical = field_validator('id')(canonical_id)


class Page(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    backups: list[Archive] = Field(max_length=200)
    offset: int = Field(ge=0, le=1000000)
    next_offset: int | None = Field(ge=0, le=1000000)

    @model_validator(mode='after')
    def consistent(self):
        if len({item.id for item in self.backups}) != len(self.backups):
            raise ValueError('Duplicitní záloha.')
        if [(item.modified * -1, item.id) for item in self.backups] != sorted((item.modified * -1, item.id) for item in self.backups):
            raise ValueError('Neplatné pořadí záloh.')
        if self.next_offset is not None and (len(self.backups) != 200 or self.next_offset != self.offset + 200):
            raise ValueError('Neplatné stránkování záloh.')
        return self


class RestoredDataset(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: str
    modified: float = Field(ge=0, le=2**53-1)
    _canonical = field_validator('id')(canonical_id)


class RestorePage(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    restores: list[RestoredDataset] = Field(max_length=200)
    offset: int = Field(ge=0, le=1000000)
    next_offset: int | None = Field(ge=0, le=1000000)

    @model_validator(mode='after')
    def consistent(self):
        if len({item.id for item in self.restores}) != len(self.restores): raise ValueError('Duplicitní sada.')
        if [(-item.modified, item.id) for item in self.restores] != sorted((-item.modified, item.id) for item in self.restores): raise ValueError('Neplatné pořadí sad.')
        if self.next_offset is not None and (len(self.restores) != 200 or self.next_offset != self.offset + 200): raise ValueError('Neplatné stránkování sad.')
        return self


def list_metadata(offset: int) -> Page:
    from newsrs.backup_api import list_backups
    try:
        source = list_backups(offset=offset, restore_offset=0)
        # Never return local restore paths, manager errors or archive contents.
        return Page.model_validate({'backups': source['backups'], 'offset': source['backup_offset'],
                                    'next_offset': source['next_backup_offset']})
    except HTTPException as error:
        raise HTTPException(error.status_code, 'Katalog záloh není dostupný.', headers={'Cache-Control':'no-store'}) from None
    except (ValidationError, KeyError, TypeError):
        raise HTTPException(409, 'Katalog záloh nelze bezpečně přečíst.', headers={'Cache-Control':'no-store'}) from None


def list_restored(offset: int) -> RestorePage:
    from newsrs.backup_api import list_backups
    try:
        source = list_backups(offset=0, restore_offset=offset)
        # Discard absolute local paths before validation and transport.
        items = [{'id': item['id'], 'modified': item['modified']} for item in source['restores']]
        return RestorePage.model_validate({'restores':items, 'offset':source['restore_offset'],
                                           'next_offset':source['next_restore_offset']})
    except HTTPException as error:
        raise HTTPException(error.status_code, 'Katalog obnovených sad není dostupný.', headers={'Cache-Control':'no-store'}) from None
    except (ValidationError, KeyError, TypeError):
        raise HTTPException(409, 'Katalog obnovených sad nelze bezpečně přečíst.', headers={'Cache-Control':'no-store'}) from None
