"""Explicit, local discovery of VST3 classes in a disposable subprocess."""
from pathlib import Path
import sys
import threading

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from newsrs.obs_video_apply import _local
from newsrs.vst3_process import Vst3Error, scan_vst3_classes

router = APIRouter(prefix='/api/v1/vst3', tags=['vst3'])
_scan_lock = threading.Lock()


def _available():
    return sys.platform == 'linux' and not Path('/.flatpak-info').exists() and Path('/usr/bin/bwrap').is_file()


@router.get('/status')
def status(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return {'available': _available()}


class ScanInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    host_path: str = Field(min_length=1, max_length=4096)
    plugin_path: str = Field(min_length=1, max_length=4096)
    confirmed: bool

    @field_validator('host_path', 'plugin_path')
    @classmethod
    def path_is_valid(cls, value):
        if not Path(value).is_absolute() or any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError('Je nutné zadat úplnou cestu.')
        return value


@router.post('/scan')
def scan(data: ScanInput, request: Request, response: Response):
    _local(request)
    response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed:
        raise HTTPException(422, 'Potvrďte načtení zvoleného efektu.')
    if not _available():
        raise HTTPException(409, 'Na tomto systému není místní VST3 sken zatím dostupný.')
    if not _scan_lock.acquire(blocking=False):
        raise HTTPException(409, 'Jiný efekt se právě načítá.')
    try:
        try:
            classes = scan_vst3_classes(data.host_path, data.plugin_path)
        except Vst3Error as error:
            raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None
        return {'classes': classes, 'compatibility_verified': False}
    finally:
        _scan_lock.release()
