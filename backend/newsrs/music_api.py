"""Local, explicit queueing of independently verified music runtimes."""
import os
from datetime import datetime,timedelta,timezone
from pathlib import Path
import subprocess
import sys
from threading import Thread
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.music_encoding import AudioFormat, flac_available
from newsrs.music_duration import FULL_TEXT_DURATION, duration_supported
from newsrs import acestep_catalog, acestep_settings, acestep_worker, music_watch_ace, vst3_flatpak
from newsrs.feeds import session_for_request
from newsrs.job_queue import JobConflict, JobNotFound, JobQueue, JobSpec, _agent_queued
from newsrs.lyrics import _current, _document_sources_confirmed
from newsrs.model_catalog import MODEL_IDS, license_acknowledged
from newsrs.model_lifecycle import model_operation_lock
from newsrs.local_ui_error import LocalUIError
from newsrs.models import GenerationJob, LyricDocument, LyricRevision, ModelLicenseAcknowledgment, MusicArtifact, MusicModelPreference
from newsrs.music_runtime import managed_engine_state, selected_runtime, runtime_for_source
from newsrs.music_watch_status import observe as observe_external_worker
from newsrs.yue_worker import WorkerError, verified_files
from newsrs.obs_video_apply import _local
from fastapi import Request

router = APIRouter(prefix="/api/v1/music", tags=["music"])
JobStatus = Literal['queued', 'running', 'cancel_requested', 'interrupted', 'failed', 'cancelled', 'succeeded']


class MusicRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_key: str = Field(min_length=36, max_length=36)
    lyric_document_id: str = Field(min_length=36, max_length=36)
    lyric_revision_id: str = Field(min_length=36, max_length=36)
    style: str = Field(default="", max_length=500)
    style_revision_id: str | None = Field(default=None, min_length=36, max_length=36)
    creation_set_revision_id: str | None = Field(default=None, min_length=36, max_length=36)
    duration_seconds: int = Field(default=45, ge=5, le=FULL_TEXT_DURATION)
    steps: int = Field(default=32, ge=1, le=64)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    prevent_early_end: bool = False
    audio_format: AudioFormat = "wav"
    model: Literal['yue2-3b-q8_0', 'yue2-3b-q5_k_m', 'yue2-3b-q6_k', 'acestep-v15-turbo'] = 'yue2-3b-q8_0'

    @field_validator("request_key", "lyric_document_id", "lyric_revision_id")
    @classmethod
    def canonical_id(cls, value):
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except (ValueError, AttributeError):
            raise ValueError("Neplatný identifikátor.") from None
        return value

    @field_validator("style")
    @classmethod
    def valid_style(cls, value):
        if any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError("Neplatný styl.")
        return value.strip()

    @field_validator('style_revision_id', 'creation_set_revision_id')
    @classmethod
    def valid_style_revision(cls, value):
        return cls.canonical_id(value) if value is not None else None


class MusicJobView(BaseModel):
    id: str
    lyric_revision_id: str
    retry_of_job_id: str | None
    retry_job_id: str | None
    title: str
    engine: str
    status: JobStatus
    model: str
    duration_seconds: int
    actual_duration_seconds: float | None
    steps: int
    prevent_early_end: bool
    progress: float | None
    progress_stage: Literal['nar_steps', 'ace_preparing', 'ace_generating', 'ace_decoding', 'ace_finishing'] | None = None
    failure_code: str | None
    result_id: str | None
    audio_format: AudioFormat = "wav"
    queue_origin: Literal['agent', 'unknown'] = 'unknown'


class MusicQueueActiveView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    active: list[MusicJobView] = Field(max_length=20)
    waiting: int = Field(ge=0, le=2**53-1)

    @model_validator(mode='after')
    def valid_active_jobs(self):
        identifiers = set()
        for job in self.active:
            if str(UUID(job.id)) != job.id or job.id in identifiers or job.status not in ('running','cancel_requested'):
                raise ValueError('Neplatný souhrn fronty.')
            identifiers.add(job.id)
        return self


class MusicQueueNextView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    job: MusicJobView | None

    @model_validator(mode='after')
    def valid_next_job(self):
        if self.job is not None:
            job = self.job
            supported = ((job.engine in ('yue2','yue2_len') and job.model in MODEL_IDS) or
                         (job.engine == 'acestep' and job.model == acestep_worker.MODEL_ID))
            if str(UUID(job.id)) != job.id or job.status != 'queued' or not supported:
                raise ValueError('Neplatná další úloha.')
        return self


class MusicJobRequestLookup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_key: str
    job: MusicJobView


class MusicJobInputView(BaseModel):
    job_id: str
    lyric_revision_id: str
    lyric_title: str
    lyric_body: str
    lyric_current: bool
    sources_current: bool
    style: str
    style_revision_id: str | None
    creation_set_revision_id: str | None
    seed: int
    duration_seconds: int
    steps: int
    model: str
    prevent_early_end: bool


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_key: str = Field(min_length=36, max_length=36)

    @field_validator("request_key")
    @classmethod
    def canonical_id(cls, value):
        return MusicRequest.canonical_id(value)


class AceAcknowledgment(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    acknowledge: Literal[True]


class AceSettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    root: str | None = Field(max_length=4096)
    expected_token: str | None = Field(pattern=r'^[0-9a-f]{64}$')
    confirmed: Literal[True]


def supported_jobs():
    return or_(and_(GenerationJob.engine.in_(['yue2', 'yue2_len']), GenerationJob.model.in_(MODEL_IDS)),
               and_(GenerationJob.engine == 'acestep', GenerationJob.model == acestep_worker.MODEL_ID))


def runtime_for_model(model: str):
    if model == acestep_worker.MODEL_ID:
        return acestep_catalog.selected_runtime()
    return selected_runtime() if model == 'yue2-3b-q8_0' else selected_runtime(model) if model in MODEL_IDS else None


def license_for_model(session: Session, model: str):
    return acestep_catalog.license_acknowledged(session) if model == acestep_worker.MODEL_ID else license_acknowledged(session)


def verified_runtime(runtime):
    return acestep_worker.verified_files(runtime) if isinstance(runtime, acestep_worker.AceRuntime) else verified_files(runtime)


def _view(session: Session, job: GenerationJob, retry_job_id: str | None = None) -> MusicJobView:
    lyric = session.get(LyricRevision, job.lyric_revision_id)
    artifact = session.get(MusicArtifact, job.result_id) if job.status == 'succeeded' and job.result_id else None
    actual_duration = artifact.frames / artifact.sample_rate if artifact and artifact.job_id == job.id and artifact.sample_rate > 0 else None
    stage = None
    progress = job.progress
    if job.engine == 'acestep' and job.status != 'succeeded':
        # The engine's numeric values are phase markers, not measured completion.
        if job.status in ('running', 'cancel_requested'):
            stage = {0.51:'ace_preparing', 0.52:'ace_generating', 0.80:'ace_decoding', 0.99:'ace_finishing'}.get(progress)
        progress = None
    elif job.engine in ('yue2', 'yue2_len') and job.status in ('running', 'cancel_requested') and progress is not None:
        stage = 'nar_steps'
    return MusicJobView(id=job.id, lyric_revision_id=job.lyric_revision_id, title=lyric.title, engine='yue2' if job.engine == 'yue2_len' else job.engine,
        retry_of_job_id=job.retry_of_job_id, retry_job_id=retry_job_id,
        status=job.status, model=job.model, duration_seconds=job.duration_seconds, audio_format=job.audio_format, steps=job.steps, prevent_early_end=job.prevent_early_end,
        queue_origin='agent' if _agent_queued(session, job.id) else 'unknown',
        actual_duration_seconds=actual_duration, progress=progress, progress_stage=stage,
        failure_code=job.failure_code, result_id=job.result_id if artifact and artifact.deleted_at is None else None)


def launch_worker() -> subprocess.Popen:
    # The child owns its model process; no shell or user text appears in argv.
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    process = subprocess.Popen([sys.executable, "-m", "newsrs.music_daemon"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=env)
    try:
        Thread(target=process.wait, daemon=True).start()
    except RuntimeError:
        # The process was already started; do not misreport or retry it.
        pass
    return process


def allow_flac_generation() -> bool:
    return sys.platform.startswith("linux") and worker_mode() == "local" and flac_available()


def worker_mode() -> Literal['local', 'external']:
    value = os.environ.get('NEWSRS_MUSIC_WORKER_MODE', 'local')
    if value not in ('local', 'external'):
        raise HTTPException(503, 'Nastavení hudebního pracovního procesu není platné.')
    return value


def external_acestep():
    return vst3_flatpak.in_flatpak() and worker_mode() == 'external'


def ace_preflight():
    if not external_acestep():return acestep_catalog.selected_runtime() is not None
    root=acestep_catalog.configured_root()
    return bool(root and music_watch_ace.request(default_database_path().parent,'preflight',root,timeout=2))


@router.get("/formats")
def music_formats():
    return {"flac_available": allow_flac_generation()}


@router.get("/runtime")
def runtime_status(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    mode = worker_mode()
    preference = session.get(MusicModelPreference, 'main')
    runtime = selected_runtime()
    engine_state, _ = managed_engine_state()
    location = ("newsrs" if engine_state == "present" else "local_studio") if runtime is not None else None
    return {"detected": runtime is not None, "engine_location": location,
            "running_in_flatpak": vst3_flatpak.in_flatpak(),
            "generation_available": sys.platform.startswith('linux'),
            "model": "yue2-3b-q8_0", "engine": "yue2",
            "variants": [{"model": model_id, "variant": model.variant,
                          "detected": (runtime is not None if model_id == 'yue2-3b-q8_0' else
                                       bool(preference and runtime_for_source(preference.source, model_id)))}
                         for model_id, model in MODEL_IDS.items()],
            "source": preference.source if preference else None, "worker_mode": mode,
            "flac_available": allow_flac_generation(),
            "acestep": {"detected": ace_preflight(),
                         "external_verifier_required": external_acestep(),
                         "license_acknowledged": acestep_catalog.license_acknowledged(session),
                         "model": acestep_worker.MODEL_ID, "model_url": acestep_catalog.MODEL_URL,
                         "license_url": acestep_catalog.LICENSE_URL},
            "external_worker": observe_external_worker(default_database_path().parent) if mode == 'external' else None,
            "license_acknowledged": license_acknowledged(session),
            "message": "Před spuštěním se ověří přesné soubory; původ a licence vah zůstávají k posouzení."}


@router.post('/acestep/acknowledgment')
def acknowledge_acestep(data: AceAcknowledgment, request: Request, response: Response, session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    if not acestep_catalog.license_acknowledged(session):
        session.add(ModelLicenseAcknowledgment(repository=acestep_catalog.REPOSITORY, revision=acestep_catalog.REVISION,
                    license_id=acestep_catalog.LICENSE_ID, license_url=acestep_catalog.LICENSE_URL))
    session.commit()
    return {'acknowledged': True, 'revision':acestep_catalog.REVISION}


@router.get('/acestep/settings')
def get_acestep_settings(request: Request, response: Response):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    configured = os.environ.get('NEWSRS_ACESTEP_ROOT', '')
    if configured:
        return {'source':'environment', 'root':configured, 'token':None}
    try: root, token = acestep_settings.read()
    except acestep_settings.SettingsError as error: raise HTTPException(409, str(error)) from None
    return {'source':'saved' if root else 'none', 'root':root, 'token':token}


@router.post('/acestep/settings')
def save_acestep_settings(data: AceSettingsInput, request: Request, response: Response):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if os.environ.get('NEWSRS_ACESTEP_ROOT', ''):
        raise HTTPException(409, 'Prostředí ACE-Step určuje nastavení při spuštění; nejprve je odeberte a aplikaci restartujte.')
    try:
        if data.root is not None:
            root=acestep_settings.clean_path(data.root)
            if external_acestep():
                if not music_watch_ace.request(default_database_path().parent,'verify_candidate',root):
                    raise HTTPException(409,'Externí hudební dohled nemohl ověřit prostředí ACE-Step. Ověřte, že běží aktuální dohled a má k němu přístup.')
            else:
                with acestep_worker.verified_files(acestep_worker.AceRuntime(Path(root))): pass
        root, token = acestep_settings.save(data.root, data.expected_token)
    except (acestep_settings.SettingsError, WorkerError, OSError, ValueError) as error:
        message=str(error) if isinstance(error,acestep_settings.SettingsError) else 'Soubory ACE-Step nejsou dostupné nebo neodpovídají vyzkoušené verzi.'
        raise HTTPException(409,message) from None
    return {'source':'saved' if root else 'none','root':root,'token':token}


@router.get("/jobs", response_model=list[MusicJobView])
def list_jobs(limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000),
              status: JobStatus | None = None, lyric_document_id: str | None = None, attention_only:bool=False,
              session: Session = Depends(session_for_request)):
    query = select(GenerationJob)
    if status is not None:
        query = query.where(GenerationJob.status == status)
    if attention_only:
        now=datetime.now(timezone.utc)
        query=query.where(GenerationJob.status.in_(('failed','interrupted')),
                          GenerationJob.updated_at >= now-timedelta(hours=24),GenerationJob.updated_at <= now)
    if lyric_document_id is not None:
        try:
            MusicRequest.canonical_id(lyric_document_id)
        except ValueError:
            raise HTTPException(422, 'Neplatný identifikátor textu.') from None
        revisions = select(LyricRevision.id).where(LyricRevision.document_id == lyric_document_id)
        query = query.where(GenerationJob.lyric_revision_id.in_(revisions))
    jobs = list(session.scalars(query.order_by(GenerationJob.created_at.desc(), GenerationJob.id).offset(offset).limit(limit)))
    children = dict(session.execute(select(GenerationJob.retry_of_job_id, GenerationJob.id)
        .where(GenerationJob.retry_of_job_id.in_([job.id for job in jobs]))).all()) if jobs else {}
    return [_view(session, job, children.get(job.id)) for job in jobs]


@router.get("/jobs/next")
def next_job(response: Response, session: Session = Depends(session_for_request)):
    """The oldest locally supported queued job; the worker rechecks at claim time."""
    response.headers['Cache-Control'] = 'no-store'
    job = session.scalar(select(GenerationJob).where(GenerationJob.status == 'queued',
        supported_jobs())
        .order_by(GenerationJob.created_at, GenerationJob.id).limit(1))
    return {'job': _view(session, job) if job is not None else None}


@router.get("/jobs/active")
def active_jobs(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text("BEGIN"))
    active = list(session.scalars(select(GenerationJob)
        .where(GenerationJob.status.in_(["running", "cancel_requested"]))
        .order_by(GenerationJob.created_at, GenerationJob.id).limit(20)))
    waiting = session.scalar(select(func.count()).select_from(GenerationJob).where(GenerationJob.status == "queued"))
    return {"active": [_view(session, job).model_dump() for job in active], "waiting": waiting}


@router.get("/jobs/by-request/{request_key}", response_model=MusicJobView)
def get_job_by_request(request_key: str, session: Session = Depends(session_for_request)):
    job = session.scalar(select(GenerationJob).where(GenerationJob.idempotency_key == request_key))
    if job is None:
        raise HTTPException(status_code=404, detail="Požadavek nebyl nalezen.")
    child = session.scalar(select(GenerationJob.id).where(GenerationJob.retry_of_job_id == job.id))
    return _view(session, job, child)


@router.get('/jobs/request-receipts/{request_key}', response_model=MusicJobRequestLookup)
def get_job_request_receipt(request_key: str, response: Response, session: Session = Depends(session_for_request)):
    try: identifier=MusicRequest.canonical_id(request_key)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    response.headers['Cache-Control']='private, no-store'
    return MusicJobRequestLookup(request_key=identifier,job=get_job_by_request(identifier,session))


@router.get('/jobs/{job_id}/input', response_model=MusicJobInputView)
def job_input(job_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN'))
    job = session.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(404, 'Úloha nebyla nalezena.', headers={'Cache-Control': 'private, no-store'})
    if job.engine == 'vst3':
        raise HTTPException(409, 'U upravené kopie není zadání generování dostupné.', headers={'Cache-Control': 'private, no-store'})
    lyric = session.get(LyricRevision, job.lyric_revision_id)
    document = session.get(LyricDocument, lyric.document_id)
    return MusicJobInputView(job_id=job.id, lyric_revision_id=lyric.id, lyric_title=lyric.title, lyric_body=lyric.body,
        lyric_current=lyric.status == 'approved' and _current(session, document.id).id == lyric.id,
        sources_current=_document_sources_confirmed(session, document), style=job.style, style_revision_id=job.style_revision_id, creation_set_revision_id=job.creation_set_revision_id, seed=job.seed,
        duration_seconds=job.duration_seconds, steps=job.steps, model=job.model, prevent_early_end=job.prevent_early_end)


@router.post("/jobs")
def create_job(data: MusicRequest, session: Session = Depends(session_for_request)):
    return _create_job(data, session)


def _create_job(data: MusicRequest, session: Session, retry_of_job_id: str | None = None, *, agent: bool = False, expected_parent: tuple[str, int] | None = None):
    mode = worker_mode()
    document = session.get(LyricDocument, data.lyric_document_id)
    lyric = session.get(LyricRevision, data.lyric_revision_id)
    if document is None or lyric is None or lyric.document_id != document.id:
        raise HTTPException(status_code=409, detail="Text nebyl nalezen nebo se změnil.")
    if not duration_supported(data.model, data.duration_seconds, data.prevent_early_end):
        raise HTTPException(422, 'Tuto délku nebo režim ukončení zvolený model nepodporuje.')
    job_engine = 'acestep' if data.model == acestep_worker.MODEL_ID else 'yue2'
    spec = JobSpec(data.lyric_revision_id, job_engine, data.model, data.duration_seconds,
                   data.seed, style=data.style, style_revision_id=data.style_revision_id, creation_set_revision_id=data.creation_set_revision_id, steps=data.steps, retry_of_job_id=retry_of_job_id, prevent_early_end=data.prevent_early_end, audio_format=data.audio_format)
    existing = session.scalar(select(GenerationJob).where(GenerationJob.idempotency_key == data.request_key))
    if existing:
        if existing.request_hash != spec.fingerprint() or (agent and not _agent_queued(session, existing.id)):
            raise HTTPException(status_code=409, detail="Identifikátor již patří jinému požadavku.")
        return {"job_id": existing.id, "status": existing.status, "created": False, "worker_started": False, "worker_mode": mode}
    if data.audio_format == "flac" and not allow_flac_generation():
        raise HTTPException(409, "FLAC vyžaduje místní hudební proces s dostupným kodekem libsndfile. Zvolte WAV.")
    if document.deleted_at is not None:
        raise HTTPException(409, 'Text byl smazán z knihovny. Vyberte jiný text.')
    if not sys.platform.startswith('linux'):
        raise HTTPException(501, 'Generování hudby zatím není na tomto systému dostupné.')
    if not license_for_model(session, data.model):
        raise HTTPException(status_code=409, detail="Před generováním potvrďte seznámení s podmínkami modelu v části Modely.")
    if (lyric.status != "approved" or _current(session, document.id).id != lyric.id
            or not _document_sources_confirmed(session, document)):
        raise HTTPException(status_code=409, detail="Text nebo jeho zdroj již není aktuálně schválený.")
    try:
        with model_operation_lock(default_database_path().parent, exclusive=False):
            job, created = (_enqueue_verified_job(data, spec, agent=True, expected_parent=expected_parent) if expected_parent is not None else
                            _enqueue_verified_job(data, spec, agent=True) if agent else _enqueue_verified_job(data, spec))
    except LocalUIError as error:
        raise HTTPException(409, detail=str(error)) from None
    started = False
    if created and mode == 'local':
        try:
            launch_worker(); started = True
        except OSError:
            pass
    return {"job_id": job.id, "status": job.status, "created": created, "worker_started": started, "worker_mode": mode}


def _enqueue_verified_job(data: MusicRequest, spec: JobSpec, *, agent: bool = False, expected_parent: tuple[str, int] | None = None):
    if data.model == acestep_worker.MODEL_ID and external_acestep():
        root=acestep_catalog.configured_root()
        if (not root or not music_watch_ace.request(default_database_path().parent,'verify_current',root)
                or acestep_catalog.configured_root()!=root):
            raise HTTPException(409,'Externí hudební dohled nemohl ověřit nastavené prostředí ACE-Step.')
    else:
        runtime = runtime_for_model(data.model)
        if runtime is None or runtime.model_id != data.model:
            raise HTTPException(status_code=409, detail="Ověřovaný lokální engine a model nebyly nalezeny.")
        try:
            # Do not enqueue if the exact tested files no longer match.
            with verified_runtime(runtime):
                pass
        except (WorkerError, OSError):
            raise HTTPException(status_code=409, detail="Soubory enginu nebo modelu nejsou dostupné či neodpovídají ověřené verzi.") from None
    engine = create_sqlite_engine(default_database_path())
    try:
        queue = JobQueue(engine)
        try:
            job, created = (queue.enqueue(data.request_key, spec, agent=True, expected_parent=expected_parent) if expected_parent is not None else
                            queue.enqueue(data.request_key, spec, agent=True) if agent else queue.enqueue(data.request_key, spec))
        except (JobConflict, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
    finally:
        engine.dispose()
    return job, created


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, data: RetryRequest, session: Session = Depends(session_for_request)):
    return _retry_job(job_id, data, session)


def _retry_job(job_id: str, data: RetryRequest, session: Session, *, agent: bool = False, expected_parent: tuple[str, int] | None = None):
    parent = session.get(GenerationJob, job_id)
    if parent is None:
        raise HTTPException(404, "Úloha nebyla nalezena.")
    supported = ((parent.engine in {'yue2', 'yue2_len'} and parent.model in MODEL_IDS)
                 or (parent.engine == 'acestep' and parent.model == acestep_worker.MODEL_ID))
    if parent.status not in {"interrupted", "failed"} or not supported:
        raise HTTPException(409, "Opakovat lze pouze přerušenou nebo neúspěšnou podporovanou úlohu.")
    lyric = session.get(LyricRevision, parent.lyric_revision_id)
    if lyric is None:
        raise HTTPException(409, "Původní text nebyl nalezen.")
    existing = session.scalar(select(GenerationJob).where(GenerationJob.idempotency_key == data.request_key))
    child = session.scalar(select(GenerationJob.id).where(GenerationJob.retry_of_job_id == parent.id))
    if child is not None and existing is None:
        raise HTTPException(409, "Tato úloha už má opakování; najdete jej ve frontě.")
    try:
        request = MusicRequest(request_key=data.request_key, lyric_document_id=lyric.document_id,
                               lyric_revision_id=lyric.id, style=parent.style, style_revision_id=parent.style_revision_id, creation_set_revision_id=parent.creation_set_revision_id, duration_seconds=parent.duration_seconds,
                               steps=parent.steps, seed=parent.seed, model=parent.model, prevent_early_end=parent.prevent_early_end, audio_format=parent.audio_format)
    except ValidationError:
        raise HTTPException(409, "Původní zadání už není podporované.") from None
    return _create_job(request, session, retry_of_job_id=parent.id, agent=agent, expected_parent=expected_parent)


@router.post("/worker/start")
def start_worker(session: Session = Depends(session_for_request)):
    if not sys.platform.startswith('linux'):
        raise HTTPException(501, 'Generování hudby zatím není na tomto systému dostupné.')
    if worker_mode() == 'external':
        raise HTTPException(409, 'Je nastaven externí pracovní proces. Spusťte jeho službu na hostiteli.')
    next_model = session.scalar(select(GenerationJob.model).where(GenerationJob.status == 'queued',
        supported_jobs()).order_by(GenerationJob.created_at, GenerationJob.id).limit(1))
    runtime = runtime_for_model(next_model) if next_model else None
    has_work = session.scalar(select(GenerationJob.id).where(GenerationJob.status == "queued").limit(1))
    if has_work is None:
        return {"started": False}
    if runtime is None or runtime.model_id != next_model:
        raise HTTPException(status_code=409, detail="Engine a model pro čekající úlohu nebyly nalezeny.")
    if not license_for_model(session, next_model):
        raise HTTPException(status_code=409, detail="Před generováním potvrďte seznámení s podmínkami modelu v části Modely.")
    try:
        with verified_runtime(runtime):
            pass
    except (WorkerError, OSError):
        raise HTTPException(status_code=409, detail="Soubory enginu nebo modelu nejsou dostupné či neodpovídají ověřené verzi.") from None
    try:
        launch_worker()
    except OSError:
        raise HTTPException(status_code=503, detail="Pracovní proces se nepodařilo spustit.") from None
    return {"started": True}


@router.post("/jobs/{job_id}/cancel", response_model=MusicJobView)
def cancel_job(job_id: str, session: Session = Depends(session_for_request)):
    engine = create_sqlite_engine(default_database_path())
    try:
        try:
            JobQueue(engine).cancel(job_id)
        except JobNotFound:
            raise HTTPException(status_code=404, detail="Úloha nebyla nalezena.") from None
        except JobConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
    finally:
        engine.dispose()
    session.expire_all()
    return _view(session, session.get(GenerationJob, job_id))
