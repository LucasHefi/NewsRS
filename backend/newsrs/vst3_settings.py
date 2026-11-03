"""Reusable, explicitly applied parameter overrides for one exact VST3 snapshot."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import Vst3ParameterSetting
from newsrs.obs_video_apply import _local
from newsrs.vst3_parameters import decode_parameters, encode_parameters
from newsrs.vst3_settings_schema import MAX_PER_EFFECT, MAX_SETTINGS, clean_name

router = APIRouter(prefix='/api/v1/vst3/settings', tags=['vst3'])
class Parameter(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: int = Field(ge=0, le=0xffffffff)
    value: float = Field(ge=0, le=1)


class SettingInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    name: str = Field(min_length=1, max_length=120)
    snapshot_signature: str = Field(pattern=r'^[a-f0-9]{64}$')
    class_id: str = Field(pattern=r'^[A-F0-9]{32}$')
    parameters: list[Parameter] = Field(max_length=128)
    tail_seconds: int = Field(ge=0, le=10)

    @field_validator('name')
    @classmethod
    def name_is_valid(cls, value): return clean_name(value)

    @field_validator('parameters')
    @classmethod
    def parameters_are_unique(cls, values):
        encode_parameters([item.model_dump() for item in values])
        return values


class DeleteInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    snapshot_signature: str = Field(pattern=r'^[a-f0-9]{64}$')
    class_id: str = Field(pattern=r'^[A-F0-9]{32}$')
    confirmed: bool


def _view(row):
    try:
        return {'id': row.id, 'name': row.name, 'snapshot_signature': row.snapshot_signature,
                'class_id': row.class_id, 'parameters': decode_parameters(row.parameters_json),
                'tail_seconds': row.tail_seconds, 'created_at': row.created_at.isoformat()}
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(409, 'Uložené nastavení nelze bezpečně načíst.') from None


@router.get('')
def list_settings(request: Request, response: Response,
                  snapshot_signature: str = Query(pattern=r'^[a-f0-9]{64}$'),
                  class_id: str = Query(pattern=r'^[A-F0-9]{32}$'),
                  session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    rows = session.scalars(select(Vst3ParameterSetting).where(
        Vst3ParameterSetting.snapshot_signature == snapshot_signature,
        Vst3ParameterSetting.class_id == class_id).order_by(Vst3ParameterSetting.name_key, Vst3ParameterSetting.id)
        .limit(MAX_PER_EFFECT + 1)).all()
    if len(rows) > MAX_PER_EFFECT:
        raise HTTPException(409, 'Příliš mnoho nastavení vyžaduje kontrolu.')
    return {'items': [_view(row) for row in rows]}


@router.post('', status_code=201)
def create_setting(data: SettingInput, request: Request, response: Response,
                   session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    same = (Vst3ParameterSetting.snapshot_signature == data.snapshot_signature,
            Vst3ParameterSetting.class_id == data.class_id)
    if session.scalar(select(func.count()).select_from(Vst3ParameterSetting)) >= MAX_SETTINGS or session.scalar(
            select(func.count()).select_from(Vst3ParameterSetting).where(*same)) >= MAX_PER_EFFECT:
        raise HTTPException(409, 'Byl dosažen limit uložených nastavení.')
    row = Vst3ParameterSetting(name=data.name, name_key=data.name.casefold(),
        snapshot_signature=data.snapshot_signature, class_id=data.class_id,
        parameters_json=encode_parameters([item.model_dump() for item in data.parameters]), tail_seconds=data.tail_seconds)
    session.add(row)
    try:
        session.flush(); result = _view(row); session.commit(); return result
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, 'Nastavení s tímto názvem pro stejný efekt už existuje.') from None


@router.post('/{setting_id}/delete')
def delete_setting(setting_id: str, data: DeleteInput, request: Request, response: Response,
                   session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed:
        raise HTTPException(422, 'Potvrďte odstranění nastavení.')
    try:
        if str(UUID(setting_id)) != setting_id: raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, 'Neplatný identifikátor nastavení.') from None
    session.execute(text('BEGIN IMMEDIATE'))
    row = session.get(Vst3ParameterSetting, setting_id)
    if row is None or (row.snapshot_signature, row.class_id) != (data.snapshot_signature, data.class_id):
        raise HTTPException(409, 'Nastavení se změnilo nebo již není dostupné.')
    session.delete(row); session.commit()
    return {'removed': setting_id}
