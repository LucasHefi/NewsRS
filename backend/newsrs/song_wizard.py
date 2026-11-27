"""Persist a song's editorial checkpoints and reuse the studio's local production paths."""
import asyncio
import json
import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs import creation_sets, lyric_generation, lyrics, music_api, music_styles, playlist, tracks
from newsrs.feeds import session_for_request
from newsrs.llm_contract import ProviderError
from newsrs.llm_providers import _local_endpoint
from newsrs.music_encoding import AudioFormat
from newsrs.music_duration import FULL_TEXT_DURATION, duration_supported
from newsrs.models import (ArticleDecision, ArticleRevision, GenerationJob, MusicStyleRevision,
                           PlaylistEvent, PromptRevision, LyricRevision)

router = APIRouter(prefix='/api/v1/song-wizard', tags=['song-wizard'])
Identifier = Annotated[str, AfterValidator(music_styles.canonical_id)]
MusicModel = Literal['yue2-3b-q8_0', 'yue2-3b-q5_k_m', 'yue2-3b-q6_k', 'acestep-v15-turbo']
logger = logging.getLogger(__name__)
LYRIC_ERRORS = {
    'configuration': 'Zkontrolujte adresu a název místního textového modelu.',
    'network': 'K místní textové službě se nelze připojit.',
    'timeout': 'Místní textová služba neodpověděla v časovém limitu.',
    'source_changed': 'Zpráva nebo její výběr se během tvorby změnily.',
    'incomplete': 'Textový model nedokončil odpověď v nastaveném limitu.',
    'refused': 'Textový model návrh nevytvořil.',
}
MUSIC_ERRORS = {
    'low_memory': 'Pro tento model není dost volné paměti GPU.',
    'source_changed': 'Text nebo jeho zdroj se změnil.',
    'invalid_output': 'Hudební model vytvořil neplatný zvukový soubor.',
}


class Start(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: Identifier
    article_id: Identifier
    article_revision_id: Identifier
    creation_set_revision_id: Identifier
    mode: Literal['manual', 'direct'] = 'manual'
    lyric_document_id: Identifier | None = None
    lyric_revision_id: Identifier | None = None
    endpoint: str = Field(default='http://127.0.0.1:11434', max_length=128)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    music_model: MusicModel | None = None
    style_revision_id: Identifier | None = None
    duration_seconds: int | None = Field(default=None, ge=5, le=FULL_TEXT_DURATION)
    audio_format: AudioFormat = "wav"

    @field_validator('endpoint')
    @classmethod
    def local_only(cls, value):
        try:
            _local_endpoint(value)
        except ProviderError:
            raise ValueError('Zadejte adresu místní služby na 127.0.0.1 nebo [::1].') from None
        return value

    @model_validator(mode='after')
    def lyric_input(self):
        if bool(self.lyric_document_id) != bool(self.lyric_revision_id):
            raise ValueError('Vyberte konkrétní schválenou verzi textu.')
        if not self.lyric_document_id and not (self.model and self.model.strip()):
            raise ValueError('Zadejte název místního modelu pro text.')
        return self


class Advance(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    approve: Literal['lyrics', 'music'] | None = None
    expected_revision_id: Identifier | None = None
    expected_artifact_id: Identifier | None = None
    expected_sequence: int | None = Field(default=None, ge=0)
    retry: bool = False

    @model_validator(mode='after')
    def approval_target(self):
        if self.approve == 'lyrics' and not self.expected_revision_id:
            raise ValueError('Chybí verze kontrolovaného textu.')
        if self.approve == 'music' and (not self.expected_artifact_id or self.expected_sequence is None):
            raise ValueError('Chybí verze kontrolované skladby.')
        return self


def _row(session, identifier):
    row = session.execute(text('SELECT * FROM song_wizard_runs WHERE request_id=:id'),
                          {'id': identifier}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, 'Postup skladby nebyl nalezen.')
    return row


def _view(session, row):
    settings = Start.model_validate_json(row['settings'])
    result = {key: row[key] for key in ('request_id', 'mode', 'stage', 'title', 'preset_name',
              'lyric_document_id', 'lyric_revision_id', 'job_id', 'artifact_id', 'entry_id', 'error')}
    job = session.get(GenerationJob, row['job_id']) if row['job_id'] else None
    decision = tracks._latest_decision(session, row['artifact_id']) if row['artifact_id'] else None
    return {**result, 'article_id': settings.article_id, 'article_revision_id': settings.article_revision_id,
            'creation_set_revision_id': settings.creation_set_revision_id,
            'created_at': datetime.fromtimestamp(row['created_at'], timezone.utc),
            'job_status': job.status if job else None, 'decision_sequence': decision.sequence if decision else 0}


@router.get('')
def list_runs(limit: int = Query(default=50, ge=1, le=200), session: Session = Depends(session_for_request)):
    rows = session.execute(text("""SELECT * FROM song_wizard_runs
        ORDER BY stage = 'queued', created_at DESC LIMIT :limit"""),
                           {'limit': limit}).mappings().all()
    return [_view(session, row) for row in rows]


@router.get('/{identifier}')
def get_run(identifier: Identifier, session: Session = Depends(session_for_request)):
    return _view(session, _row(session, identifier))


def _selected(session, settings, selection_id=None):
    source = session.get(ArticleRevision, settings.article_revision_id)
    if (not source or source.article_id != settings.article_id
            or not lyrics._source_is_confirmed(session, source, selection_id)):
        raise HTTPException(409, 'Zpráva se změnila nebo již není vybraná.')
    return source


def _style(session, settings, preset):
    style = session.get(MusicStyleRevision, settings.style_revision_id or preset.style_revision_id)
    if not style or not style.enabled or music_styles._current(session, style.style_id).id != style.id:
        raise HTTPException(409, 'Hudební styl se změnil nebo je pozastavený.')
    return style


def _music_settings(settings, preset):
    duration = settings.duration_seconds or preset.duration_seconds
    model = settings.music_model or preset.model
    prevent = preset.prevent_early_end and model != 'acestep-v15-turbo' and duration != FULL_TEXT_DURATION
    if not duration_supported(model, duration, prevent):
        raise HTTPException(422, 'Tuto délku zvolený hudební model nepodporuje.')
    return model, duration, prevent


@router.post('')
def start_run(data: Start, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    existing = session.execute(text('SELECT * FROM song_wizard_runs WHERE request_id=:id'),
                               {'id': data.request_id}).mappings().one_or_none()
    if existing:
        if Start.model_validate_json(existing['settings']) != data:
            raise HTTPException(409, 'Identifikátor již patří jinému zadání.')
        return _view(session, existing)
    if data.audio_format == "flac" and not music_api.allow_flac_generation():
        raise HTTPException(409, "FLAC vyžaduje místní hudební proces s dostupným kodekem libsndfile. Zvolte WAV.")
    source = _selected(session, data)
    selection = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == source.article_id)
                               .order_by(ArticleDecision.sequence.desc()).limit(1))
    preset = creation_sets.require_current_revision(session, data.creation_set_revision_id)
    _style(session, data, preset)
    _music_settings(data, preset)
    title = source.title[:200]
    if data.lyric_document_id:
        document = lyrics._document(session, data.lyric_document_id)
        current = lyrics._current(session, document.id)
        if (document.article_revision_id != source.id or current.id != data.lyric_revision_id
                or current.status != 'approved' or not lyrics._document_sources_confirmed(session, document)):
            raise HTTPException(409, 'Vybraný text již není aktuálně schválený pro tuto zprávu.')
        title = current.title
    session.execute(text("""INSERT INTO song_wizard_runs
        (request_id,settings,title,preset_name,selection_id,mode,stage,lyric_document_id,lyric_revision_id,created_at)
        VALUES(:id,:settings,:title,:preset,:selection,:mode,:stage,:doc,:revision,:stamp)"""),
        {'id': data.request_id, 'settings': data.model_dump_json(), 'title': title, 'preset': preset.name,
         'selection': selection.id, 'mode': data.mode, 'stage': 'music' if data.lyric_document_id else 'lyrics',
         'doc': data.lyric_document_id, 'revision': data.lyric_revision_id, 'stamp': time.time()})
    session.commit()
    return get_run(data.request_id, session)


def _key(row, action):
    return str(uuid5(UUID(row['request_id']), action))


def abandon_deleted_input(session, *, lyric_id=None, artifact_id=None, job_id=None):
    matching = """stage != 'queued' AND (lyric_document_id = :lyric_id OR artifact_id = :artifact_id OR job_id = :job_id)"""
    parameters = {'lyric_id': lyric_id, 'artifact_id': artifact_id, 'job_id': job_id}
    if session.execute(text(f'SELECT 1 FROM song_wizard_runs WHERE {matching} AND claim IS NOT NULL AND available_at > :now LIMIT 1'),
                       {**parameters, 'now': time.time()}).first():
        raise HTTPException(409, 'Položku právě zpracovává průvodce skladbou. Zkuste to za okamžik.')
    session.execute(text(f'UPDATE song_wizard_runs SET error = :error, claim = NULL, available_at = 0 WHERE {matching}'), {
        **parameters, 'error': 'Text byl smazán z knihovny.' if lyric_id else 'Skladba byla smazána z knihovny.',
    })


async def _step(session, row, action):
    settings = Start.model_validate_json(row['settings'])
    _selected(session, settings, row['selection_id'])
    preset = creation_sets.require_current_revision(session, settings.creation_set_revision_id)
    stage = row['stage']
    if row['lyric_document_id']:
        lyrics._document(session, row['lyric_document_id'])
    if row['artifact_id']:
        tracks._track(session, row['artifact_id'])
    if stage == 'lyrics':
        prompt = session.get(PromptRevision, preset.prompt_revision_id)
        data = lyric_generation.LocalGenerationInput(
            request_key=_key(row, f"lyrics-{row['attempt']}"), article_id=settings.article_id,
            article_revision_id=settings.article_revision_id, creation_set_revision_id=preset.id,
            prompt_id=prompt.template_id, prompt_revision_id=prompt.id, title=row['title'],
            model=settings.model, endpoint=settings.endpoint, style=preset.lyric_style,
            output_limit=preset.output_limit, timeout_seconds=preset.timeout_seconds)
        session.rollback()
        generated = await lyric_generation.generate_local(data, session)
        if generated.status == 'running':
            return {}
        if generated.status != 'completed':
            return {'error': LYRIC_ERRORS.get(generated.failure_code, 'Tvorba textu se nedokončila. Zkontrolujte místní textovou službu.'),
                    'attempt': row['attempt'] + 1}
        # Only the revision produced by the generator is eligible for automatic approval.
        original = session.scalar(select(LyricRevision).where(LyricRevision.document_id == generated.document_id,
                                                               LyricRevision.sequence == 1))
        return {'stage': 'lyric_review', 'lyric_document_id': generated.document_id,
                'lyric_revision_id': original.id, 'title': original.title}
    if stage == 'lyric_review':
        session.rollback()
        session.execute(text('BEGIN IMMEDIATE'))
        current = lyrics._current(session, row['lyric_document_id'])
        if current.status != 'approved' and (action.approve == 'lyrics' or settings.mode == 'direct'):
            expected = action.expected_revision_id if action.approve else row['lyric_revision_id']
            approved = lyrics._approve_locked(current.document_id, lyrics.ApproveInput(expected_revision_id=expected), session)
            current = session.get(LyricRevision, approved.current.id)
        elif action.approve and action.expected_revision_id != current.id:
            raise HTTPException(409, 'Text mezitím někdo změnil.')
        if current.status == 'approved':
            return {'stage': 'music', 'lyric_revision_id': current.id, 'title': current.title}
        return {'lyric_revision_id': current.id, 'title': current.title}
    if stage == 'music':
        if not row['job_id']:
            style = _style(session, settings, preset)
            model, duration, prevent = _music_settings(settings, preset)
            data = music_api.MusicRequest(request_key=_key(row, 'music'), lyric_document_id=row['lyric_document_id'],
                lyric_revision_id=row['lyric_revision_id'], style=style.instruction, style_revision_id=style.id,
                creation_set_revision_id=preset.id, duration_seconds=duration, audio_format=settings.audio_format,
                model=model, steps=preset.steps, seed=preset.seed,
                prevent_early_end=prevent)
            result = music_api.create_job(data, session)
            return {'job_id': result['job_id']}
        job = session.get(GenerationJob, row['job_id'])
        if job.status == 'succeeded':
            tracks._track(session, job.result_id)
            return {'stage': 'music_review', 'artifact_id': job.result_id}
        if job.status in ('failed', 'interrupted') and action.retry:
            result = music_api.retry_job(job.id, music_api.RetryRequest(request_key=_key(row, 'retry-' + job.id)), session)
            return {'job_id': result['job_id']}
        if job.status == 'cancelled':
            return {'error': 'Hudební úloha byla zrušena.'}
        if job.status in ('failed', 'interrupted'):
            return {'error': MUSIC_ERRORS.get(job.failure_code, 'Tvorba hudby se nedokončila. Ověřte stav hudebního modelu.')}
        return {}
    decision = tracks._latest_decision(session, row['artifact_id'])
    if action.approve and (action.expected_artifact_id != row['artifact_id']
                           or action.expected_sequence != (decision.sequence if decision else 0)):
        raise HTTPException(409, 'Skladba se od kontroly změnila.')
    if not decision or decision.decision != 'approved':
        if settings.mode == 'direct' and decision:
            raise HTTPException(409, 'Skladba již má redakční rozhodnutí. Zkontrolujte ji v knihovně.')
        if settings.mode != 'direct' and not action.approve:
            return {}
        tracks._decide_track(row['artifact_id'], tracks.DecisionInput(decision='approved',
                             expected_sequence=decision.sequence if decision else 0), session)
    # The add event retains the original entry even after an operator removes it.
    # Replaying a checkpoint must never undo their removal.
    event = session.scalar(select(PlaylistEvent).where(PlaylistEvent.action == 'added',
                           PlaylistEvent.artifact_id == row['artifact_id']).order_by(PlaylistEvent.revision).limit(1))
    if event:
        entry = next(item for item in json.loads(event.order_json) if item['artifact_id'] == row['artifact_id'])
        return {'stage': 'queued', 'entry_id': entry['entry_id']}
    result = playlist.add_entry(playlist.AddEntry(expected_revision=playlist._state(session).revision,
                                                 artifact_id=row['artifact_id']), session)
    entry = next(item for item in result['entries'] if item['artifact_id'] == row['artifact_id'])
    return {'stage': 'queued', 'entry_id': entry['id']}


def _advance(identifier, action, session, *, background=False):
    session.execute(text('BEGIN IMMEDIATE'))
    row = _row(session, identifier)
    now = time.time()
    if action.approve and row['claim'] and row['available_at'] > now:
        raise HTTPException(409, 'Průvodce právě ověřuje stav. Zopakujte schválení za okamžik.')
    if (row['stage'] == 'queued' or (row['claim'] and row['available_at'] > now)
            or (row['error'] and not action.retry) or (background and row['available_at'] > now)):
        return _view(session, row)
    if action.approve and (row['mode'] != 'manual' or row['stage'] != {'lyrics': 'lyric_review', 'music': 'music_review'}[action.approve]):
        raise HTTPException(409, 'Postup se změnil. Znovu načtěte aktuální krok.')
    claim = str(uuid4())
    session.execute(text('UPDATE song_wizard_runs SET claim=:claim, available_at=:until WHERE request_id=:id'),
                    {'id': identifier, 'claim': claim, 'until': now + 300})
    session.commit()
    try:
        changes = asyncio.run(_step(session, row, action))
    except HTTPException as exc:
        session.rollback()
        changes = {'error': str(exc.detail)[:1000]}
    except Exception:
        session.rollback()
        logger.exception('Nepodařilo se dokončit krok průvodce skladbou.')
        changes = {'error': 'Krok se nepodařilo dokončit. Zkontrolujte stav a zkuste jej znovu.'}
    # A checked lyric approval and its checkpoint commit together. Outside operations
    # (provider call, worker queue, track decision, playlist append) have durable receipts.
    changes.setdefault('error', None)
    waiting = changes.get('stage', row['stage']) == row['stage']
    delay = 5 if row['mode'] == 'manual' and row['stage'].endswith('_review') else 2
    changes.update(claim=None, available_at=time.time() + (delay if waiting else 0))
    assignments = ', '.join(f'{key}=:{key}' for key in changes)
    session.execute(text(f'UPDATE song_wizard_runs SET {assignments} WHERE request_id=:id AND claim=:owner'),
                    {**changes, 'id': identifier, 'owner': claim})
    session.commit()
    return get_run(identifier, session)


@router.post('/{identifier}/advance')
def advance_run(identifier: Identifier, action: Advance, session: Session = Depends(session_for_request)):
    return _advance(identifier, action, session)


def _worker(stop):
    open_session = contextmanager(session_for_request)
    while not stop.is_set():
        try:
            with open_session() as session:
                identifier = session.execute(text("""SELECT request_id FROM song_wizard_runs
                    WHERE stage!='queued' AND error IS NULL AND available_at <= :now
                    ORDER BY available_at, created_at LIMIT 1"""), {'now': time.time()}).scalar_one_or_none()
                session.rollback()
                if identifier and not stop.is_set():
                    _advance(identifier, Advance(), session, background=True)
                    continue
        except HTTPException:
            pass  # Database has not been initialized yet.
        except Exception:
            logger.warning('Postupy skladeb zatím nejsou dostupné.', exc_info=True)
        stop.wait(2)


def start_worker():
    stop = threading.Event()
    thread = threading.Thread(target=_worker, args=(stop,), name='newsrs-song-wizard', daemon=True)
    thread.start()
    return stop, thread


def validate_backup(db):
    """Check pinned inputs and checkpoint ownership before permitting a restore."""
    for row in db.execute('SELECT * FROM song_wizard_runs'):
        settings = Start.model_validate_json(row['settings'])
        if (row['request_id'] != settings.request_id or row['mode'] != settings.mode
                or type(row['attempt']) is not int or row['attempt'] < 0
                or not 0 < row['created_at'] < 253402300799):
            raise ValueError('Invalid song request')
        source = db.execute("""SELECT revision_id FROM article_decisions
            WHERE id=? AND article_id=? AND decision='selected'""", (row['selection_id'], settings.article_id)).fetchone()
        preset = db.execute('SELECT name FROM creation_set_revisions WHERE id=?',
                            (settings.creation_set_revision_id,)).fetchone()
        if not source or source[0] != settings.article_revision_id or not preset or preset[0] != row['preset_name']:
            raise ValueError('Invalid song inputs')
        stage = row['stage']
        if stage not in ('lyrics', 'lyric_review', 'music', 'music_review', 'queued'):
            raise ValueError('Invalid production checkpoint')
        if (bool(row['lyric_document_id']) != (stage != 'lyrics') or bool(row['lyric_revision_id']) != (stage != 'lyrics')
                or bool(row['artifact_id']) != (stage in ('music_review', 'queued'))
                or bool(row['entry_id']) != (stage == 'queued')):
            raise ValueError('Missing production result')
        if row['lyric_document_id']:
            doc = db.execute("""SELECT d.article_revision_id FROM lyric_documents d JOIN lyric_revisions r
                ON r.document_id=d.id WHERE d.id=? AND r.id=?""",
                (row['lyric_document_id'], row['lyric_revision_id'])).fetchone()
            if not doc or doc[0] != settings.article_revision_id:
                raise ValueError('Invalid song lyric')
            if settings.lyric_document_id:
                if (settings.lyric_document_id != row['lyric_document_id']
                        or settings.lyric_revision_id != row['lyric_revision_id']):
                    raise ValueError('Invalid reused lyric')
            else:
                generated = db.execute("""SELECT request_key FROM lyric_generations WHERE document_id=?
                    AND creation_set_revision_id=? AND provider='local' AND status='completed'""",
                    (row['lyric_document_id'], settings.creation_set_revision_id)).fetchone()
                if not generated or generated[0] != _key(row, f"lyrics-{row['attempt']}"):
                    raise ValueError('Invalid generated lyric')
        if row['job_id'] or row['artifact_id']:
            job = db.execute("""SELECT result_id FROM generation_jobs WHERE id=? AND lyric_revision_id=?
                AND creation_set_revision_id=?""", (row['job_id'], row['lyric_revision_id'],
                settings.creation_set_revision_id)).fetchone()
            if not job or (row['artifact_id'] and job[0] != row['artifact_id']):
                raise ValueError('Invalid song job')
