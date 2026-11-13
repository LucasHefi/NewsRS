"""Explicit management of the one pinned and locally tested music model."""
from datetime import datetime, timezone
from pathlib import Path
import os
import shutil
import stat
import sys
import time
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.model_catalog import (ALTERNATIVES, ENGINE_REVISION, ENGINE_URL, FILES, MODEL_IDS, LICENSE_URL, MODEL_URL,
                                  PUBLISHER, REPOSITORY, REVISION, UPSTREAM_URL, license_acknowledged)
from newsrs.model_downloads import DownloadError, RESERVE, discard_partials, manager, remove_managed_model
from newsrs.model_lifecycle import model_operation_lock, removable_identity
from newsrs.models import GenerationJob, ModelLicenseAcknowledgment, MusicModelPreference
from newsrs.local_ui_error import LocalUIError
from newsrs.music_lock import quiet_music
from newsrs.obs_video_apply import _local
from newsrs.music_runtime import managed_engine_state, runtime_for_source
from newsrs.engine_install import EngineInstallError, import_local_engine
from newsrs.yue_worker import WorkerError, verified_files, verify_unchanged

router = APIRouter(prefix='/api/v1/models', tags=['models'])
_verify_lock = Lock()
ModelId = Literal['yue2-3b-q8_0', 'yue2-3b-q5_k_m', 'yue2-3b-q6_k']


class Acknowledgment(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    acknowledge: Literal[True]


class SourceSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    source: Literal['local_studio', 'managed']
    expected_revision: int = Field(ge=0)
    model: ModelId = 'yue2-3b-q8_0'


class ModelSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    model: ModelId = 'yue2-3b-q8_0'


class ResetPartials(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    confirm: Literal[True]
    model: ModelId = 'yue2-3b-q8_0'


class RemoveModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    confirm: Literal[True]
    model: ModelId
    expected_identity: str = Field(pattern=r'^[0-9a-f]{64}$')


def _ack(session: Session) -> bool:
    return license_acknowledged(session)


def _preference(session: Session) -> MusicModelPreference:
    preference = session.get(MusicModelPreference, 'main')
    if preference is None:
        raise HTTPException(503, 'Nastavení modelů není připravené. Spusťte databázové migrace.')
    return preference


def _file_status(directory: Path, name: str, expected: int, *, removable=False):
    def inspect(path: Path):
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                return None
            return info
        except OSError:
            return None
    full = inspect(directory / name)
    partial = inspect(directory / (name + '.part'))
    result = {'present': full is not None, 'size_bytes': full.st_size if full else None,
              'partial_bytes': partial.st_size if partial else None,
              'expected_size_bytes': expected, 'integrity': 'not_checked'}
    if removable:
        if sys.platform == 'win32' and full is not None:
            from newsrs.windows_model_removal import identity
            result['removal_identity'] = identity(default_database_path().parent, name)
        else:
            result['removal_identity'] = removable_identity(name, full)
    return result


def _model_storage_free(base: Path) -> int | None:
    """Estimate free space on the nearest existing model directory's volume.

    Do not create directories or follow links while inspecting the managed
    path. The downloader performs its own authoritative check when it starts.
    """
    directory = base
    try:
        for name in ('models', 'yue2-gguf', REVISION):
            candidate = directory / name
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                break
            if not stat.S_ISDIR(info.st_mode):
                return None
            directory = candidate
        return shutil.disk_usage(directory).free
    except OSError:
        return None


@router.get('')
def catalog(session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN'))
    preference = _preference(session)
    base = default_database_path().parent
    managed = base / 'models' / 'yue2-gguf' / REVISION
    studio = Path.home() / '.local/share/localhost-recording-studio/models/yue2-3b/gguf'
    free = _model_storage_free(base)
    return {
        'repository': REPOSITORY, 'publisher': PUBLISHER, 'revision': REVISION, 'model_url': MODEL_URL,
        'upstream_url': UPSTREAM_URL, 'license_id': 'CC BY-NC 4.0', 'license_url': LICENSE_URL,
        'engine_url': ENGINE_URL, 'engine_revision': ENGINE_REVISION, 'managed_engine_state': managed_engine_state()[0],
        'download_supported': sys.platform.startswith('linux') or sys.platform == 'win32',
        'removal_supported': sys.platform.startswith('linux') or sys.platform == 'win32',
        'license_acknowledged': _ack(session), 'selected_source': preference.source, 'preference_revision': preference.revision,
        'disk_free_bytes': free, 'disk_reserve_bytes': RESERVE, 'download': manager.status(),
        'sources': [{'id': source, 'detected': runtime_for_source(source) is not None,
                     'files': [{'name': f.name, 'sha256': f.sha256, 'variant': f.variant,
                                **_file_status(path, f.name, f.size)} for f in FILES]}
                    for source, path in [('local_studio', studio), ('managed', managed)]],
        'alternatives': [{'name': f.name, 'variant': f.variant, 'size_bytes': f.size,
                          'sha256': f.sha256, 'available': True, 'generation_tested': True} for f in ALTERNATIVES],
        'variants': [{'model': model_id, 'variant': f.variant, 'name': f.name,
                      'expected_size_bytes': f.size, 'sha256': f.sha256,
                      'sources': [{'id': source,
                                   'detected': runtime_for_source(source, model_id) is not None,
                                   **_file_status(path, f.name, f.size, removable=source == 'managed'),
                                   **({'removal_identity': None} if source != 'managed' else {})}
                                  for source, path in [('local_studio', studio), ('managed', managed)]]}
                     for model_id, f in MODEL_IDS.items()],
    }


@router.post('/acknowledgment')
def acknowledge(data: Acknowledgment, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    if not _ack(session):
        session.add(ModelLicenseAcknowledgment(repository=REPOSITORY, revision=REVISION,
            license_id='cc-by-nc-4.0', license_url=LICENSE_URL))
    session.commit()
    return {'acknowledged': True, 'revision': REVISION}


@router.post('/engine/import-local')
def import_engine():
    try:
        return import_local_engine()
    except EngineInstallError as error:
        raise HTTPException(409, str(error)) from None


@router.post('/verify/{source}')
def verify(source: Literal['local_studio', 'managed'], model: ModelId = 'yue2-3b-q8_0'):
    runtime = runtime_for_source(source) if model == 'yue2-3b-q8_0' else runtime_for_source(source, model)
    if runtime is None:
        raise HTTPException(409, 'Požadované soubory nebo engine nebyly nalezeny.')
    if not _verify_lock.acquire(blocking=False):
        raise HTTPException(409, 'Jiná kontrola souborů již probíhá.')
    try:
        with verified_files(runtime) as files:
            verify_unchanged(files)
    except (WorkerError, OSError):
        raise HTTPException(409, 'Soubory nejsou dostupné, změnily se nebo neodpovídají očekávaným kontrolním součtům.') from None
    finally:
        _verify_lock.release()
    return {'source': source, 'model': model, 'verified_at': datetime.now(timezone.utc).isoformat(), 'revision': REVISION,
            'message': 'Součty odpovídají zaznamenaným souborům; původ místní kopie tím není prokázán.'}


@router.post('/select')
def select_source(data: SourceSelection, session: Session = Depends(session_for_request)):
    if not _ack(session):
        raise HTTPException(409, 'Nejprve potvrďte seznámení s podmínkami této verze modelu.')
    if _preference(session).revision != data.expected_revision:
        raise HTTPException(409, 'Nastavení mezitím někdo změnil; obnovte je.')
    verify(data.source, data.model)
    session.rollback()
    session.execute(text('BEGIN IMMEDIATE'))
    preference = _preference(session)
    if preference.revision != data.expected_revision:
        raise HTTPException(409, 'Nastavení mezitím někdo změnil; obnovte je.')
    if preference.source != data.source:
        preference.source = data.source
        preference.revision += 1
    revision = preference.revision
    session.commit()
    return {'source': data.source, 'preference_revision': revision}


@router.post('/download', status_code=202)
def download(data: ModelSelection | None = None, session: Session = Depends(session_for_request)):
    if not _ack(session):
        raise HTTPException(409, 'Nejprve potvrďte seznámení s podmínkami této verze modelu.')
    try:
        if data is None or data.model == 'yue2-3b-q8_0': manager.start()
        else: manager.start('download', data.model)
    except (DownloadError, OSError) as error:
        raise HTTPException(409, str(error) if isinstance(error, DownloadError) else 'Úložiště modelů není dostupné.') from None
    return {'started': True}


@router.post('/import-local', status_code=202)
def import_local(data: ModelSelection | None = None, session: Session = Depends(session_for_request)):
    if not _ack(session):
        raise HTTPException(409, 'Nejprve potvrďte seznámení s podmínkami této verze modelu.')
    try:
        if data is None or data.model == 'yue2-3b-q8_0': manager.start('import')
        else: manager.start('import', data.model)
    except (DownloadError, OSError) as error:
        raise HTTPException(409, str(error) if isinstance(error, DownloadError) else 'Úložiště modelů není dostupné.') from None
    return {'started': True}


@router.post('/download/cancel')
def cancel_download():
    if not manager.cancel():
        raise HTTPException(409, 'Příprava modelů v této instanci právě neběží.')
    return {'cancel_requested': True}


@router.post('/download/reset')
def reset_download(data: ResetPartials, request: Request, response: Response):
    _local(request)
    response.headers['Cache-Control'] = 'no-store'
    try:
        if sys.platform == 'win32':
            from newsrs.windows_model_removal import discard_partials as windows_discard_partials
            removed = windows_discard_partials(default_database_path().parent, data.model)
        else:
            removed = discard_partials(data.model)
    except (DownloadError, OSError) as error:
        raise HTTPException(409, str(error) if isinstance(error, DownloadError) else
                            'Úložiště modelů není dostupné; část souborů již mohla být odstraněna. Obnovte stav modelů.') from None
    manager.clear_failure()
    return {'removed_bytes': removed}


@router.post('/managed/remove')
def remove_model(data: RemoveModel, request: Request, response: Response, session: Session = Depends(session_for_request)):
    _local(request)
    response.headers['Cache-Control'] = 'no-store'
    return _remove_model(data, session)


def _remove_model(data: RemoveModel, session: Session, *, expected_dataset_tag: str | None = None, deadline: float | None = None,
                  agent_request_id: str | None = None, expected_policy_revision: int | None = None):
    """Shared guarded operation; agent dispatch also checks dataset and deadline under the lock."""
    try:
        from contextlib import ExitStack
        with ExitStack() as stack:
            base = default_database_path().parent
            if sys.platform == 'win32':
                from newsrs.windows_model_removal import removal_guard, remove
                directory = stack.enter_context(removal_guard(base))
            else:
                stack.enter_context(model_operation_lock(base, exclusive=True))
                stack.enter_context(quiet_music(base))
            session.execute(text('BEGIN IMMEDIATE'))
            if expected_dataset_tag is not None:
                from newsrs.agent_hls_status import _dataset_tag
                db_rows = session.execute(text('PRAGMA database_list')).mappings().all()
                main = next((row['file'] for row in db_rows if row['name'] == 'main'), '')
                if (not main or not os.path.samefile(main, default_database_path()) or _dataset_tag() != expected_dataset_tag
                        or deadline is None or time.time() >= deadline):
                    raise HTTPException(409, 'Datová složka nebo platnost žádosti se změnila.')
                row = session.execute(text('SELECT status,policy_revision FROM agent_model_removal_requests WHERE id=:id'),
                                      {'id':agent_request_id}).mappings().one_or_none()
                setting = session.execute(text('SELECT revision FROM agent_model_removal_policy WHERE id=1')).scalar_one_or_none()
                if (row is None or row['status'] != 'executing' or type(expected_policy_revision) is not int
                        or row['policy_revision'] != expected_policy_revision or (setting or 0) != expected_policy_revision):
                    raise HTTPException(409, 'Žádost nebo pravidlo odstranění se změnilo.')
            pending = session.scalar(select(GenerationJob.id).where(
                GenerationJob.engine.in_(['yue2', 'yue2_len']), GenerationJob.model == data.model,
                GenerationJob.status.in_(['queued', 'running', 'cancel_requested'])).limit(1))
            if pending:
                raise HTTPException(409, 'Tuto variantu používá čekající nebo běžící úloha. Nejprve ji dokončete nebo zrušte.')
            removed = (remove(directory, data.model, data.expected_identity) if sys.platform == 'win32'
                       else remove_managed_model(data.model, data.expected_identity))
            session.commit()
        manager.clear_failure()
        return {'model': data.model, 'removed_bytes': removed}
    except (DownloadError, LocalUIError, OSError) as error:
        raise HTTPException(409, str(error) if isinstance(error, (DownloadError, LocalUIError)) else
                            'Odstranění nelze ověřit. Obnovte stav modelů.') from None
