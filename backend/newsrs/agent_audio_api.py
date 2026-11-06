"""Opt-in, loopback-only, scope-limited API for agent reads and playlist edits.

Run with ``python -m newsrs.agent_audio_api``. This does not protect or
replace the ordinary development API, nor is it a remote-access gateway.
"""
from hmac import compare_digest
import ipaddress
import os
import re
import signal
import socket
import sys
import tempfile
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Path as ApiPath, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from newsrs.feeds import FeedView, session_for_request
from newsrs.prompts import PromptView, RevisionView, get_template, view as prompt_view, list_prompts as list_prompt_views
from newsrs.articles import ArticleView, DecisionFilter, list_articles
from newsrs.agent_articles import AgentDecisionInput, AgentDecisionResult, ArticleDecisionContext, read_context, decide as agent_decide
from newsrs.lyrics import LyricView, LyricRevisionView, _view as lyric_view, _revision_view, list_lyrics as list_lyric_views
from newsrs.agent_lyrics import AgentLyricCreate, AgentLyricEdit, AgentLyricCreation, AgentLyricUpdate, create as agent_lyric_create, edit as agent_lyric_edit
from newsrs.agent_jobs import AgentJobCreation, AgentJobContext, AgentJobCancel, AgentJobCancellation, AgentJobRetry, AgentJobRetryResult, create as agent_job_create, context as agent_job_context, cancel as agent_job_cancel, retry as agent_job_retry
from newsrs.agent_tracks import TrackListItem, TrackContext, TrackDecisionInput, TrackDecisionResult, context as agent_track_context, decide as agent_track_decide
from newsrs.models import Feed, GenerationJob, LyricDocument, LyricRevision, PromptRevision
from newsrs.music_api import JobStatus, MusicJobView, MusicRequest, _view as job_view, list_jobs
from newsrs.tracks import stream_track, list_tracks as list_track_views
from newsrs.playlist import (AddEntry, ExpectedRevision, Reorder, get_playlist, get_rules,
                             playlist_audio, _add_entry, _remove_entry, _reorder)
from newsrs.playback_lease import (LeaseRequest, PlaybackReport, acquire as acquire_playback,
                                   heartbeat as heartbeat_playback, release as release_playback, current_report)
from newsrs.visual_media import _scene, _scene_revision_detail, asset_content, list_scenes as list_visual_scenes, _create_scene, _update_scene, SceneInput, SceneUpdate
from newsrs.agent_scenes import SceneView, SceneRevisionView, SceneRevisionDetail, AgentSceneCreate, AgentSceneUpdate
from newsrs import agent_obs_video, stream_profiles

app = FastAPI(title='NewsRS local agent audio', docs_url=None, redoc_url=None, openapi_url=None)
app.state.unix_listener = False
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]'])
TOKEN_PATTERN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
TOKENS = {'playlist': 'NEWSRS_AGENT_PLAYLIST_TOKEN', 'audio': 'NEWSRS_AGENT_AUDIO_TOKEN',
          'news': 'NEWSRS_AGENT_NEWS_TOKEN', 'lyrics': 'NEWSRS_AGENT_LYRICS_TOKEN', 'jobs': 'NEWSRS_AGENT_JOBS_TOKEN',
          'news_write': 'NEWSRS_AGENT_NEWS_WRITE_TOKEN', 'lyrics_write': 'NEWSRS_AGENT_LYRICS_WRITE_TOKEN',
          'jobs_write': 'NEWSRS_AGENT_JOBS_WRITE_TOKEN', 'jobs_cancel': 'NEWSRS_AGENT_JOBS_CANCEL_TOKEN',
          'tracks': 'NEWSRS_AGENT_TRACKS_TOKEN', 'track_audio': 'NEWSRS_AGENT_TRACK_AUDIO_TOKEN',
          'tracks_write': 'NEWSRS_AGENT_TRACKS_WRITE_TOKEN',
          'playlist_write': 'NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', 'visual': 'NEWSRS_AGENT_VISUAL_TOKEN',
          'scenes': 'NEWSRS_AGENT_SCENES_TOKEN',
          'prompts': 'NEWSRS_AGENT_PROMPTS_TOKEN',
          'scenes_write': 'NEWSRS_AGENT_SCENES_WRITE_TOKEN',
          'playback': 'NEWSRS_AGENT_PLAYBACK_TOKEN',
          'stream_settings': 'NEWSRS_AGENT_STREAM_SETTINGS_TOKEN',
          'stream_settings_write': 'NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN',
          'obs_video_preview': 'NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN',
          'obs_video_write': 'NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN'}


@app.exception_handler(RequestValidationError)
async def hide_invalid_input(_request, _exc):
    # Never echo invalid profile fields, URLs, or accidental credentials.
    return JSONResponse(status_code=422, content={'detail': 'Zkontrolujte prosím zadané údaje.'})


@app.middleware('http')
async def local_transport(request: Request, call_next):
    # The supported launcher disables proxy headers and listens on 127.0.0.1.
    # Forwarding or browser access is deliberately not supported here.
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError:
        peer = None
    forwarded = any(name.lower() == b'forwarded' or name.lower().startswith(b'x-forwarded-') for name, _ in request.scope['headers'])
    # A peer address is absent on uvicorn's Unix socket. Accept that only when
    # this process was started by the dedicated private-socket launcher.
    unix_peer = request.client is None and app.state.unix_listener
    if (not unix_peer and (peer is None or not peer.is_loopback)) or forwarded or 'origin' in request.headers:
        return JSONResponse(status_code=403, content={'detail': 'Přístup není povolen.'}, headers={'Cache-Control': 'no-store'})
    response = await call_next(request)
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


def _authorized(request: Request, scope: str):
    configured = {name: os.environ.get(env_name) for name, env_name in TOKENS.items()}
    # Misconfiguration must not accidentally create shared, predictable or
    # partially usable identities. A scope may deliberately be absent.
    if any(value is not None and TOKEN_PATTERN.fullmatch(value) is None for value in configured.values()):
        raise HTTPException(503, 'Přístupové oprávnění není správně nastavené.')
    values = [value for value in configured.values() if value is not None]
    if any(compare_digest(left, right) for index, left in enumerate(values) for right in values[index + 1:]):
        raise HTTPException(503, 'Přístupové oprávnění není správně nastavené.')
    expected = configured[scope]
    if expected is None:
        raise HTTPException(503, 'Požadované oprávnění není nastavené.')
    headers = request.headers.getlist('authorization')
    scheme, separator, token = headers[0].partition(' ') if len(headers) == 1 else ('', '', '')
    if scheme.lower() != 'bearer' or separator != ' ':
        raise HTTPException(401, 'Přístupové oprávnění chybí nebo není platné.', headers={'WWW-Authenticate': 'Bearer'})
    if TOKEN_PATTERN.fullmatch(token) is None:
        raise HTTPException(401, 'Přístupové oprávnění chybí nebo není platné.', headers={'WWW-Authenticate': 'Bearer'})
    expected_match = compare_digest(token, expected)
    other_match = any(compare_digest(token, value) for name, value in configured.items() if name != scope and value is not None)
    if expected_match:
        return
    if other_match:
        raise HTTPException(403, 'Oprávnění pro tuto operaci chybí.')
    raise HTTPException(401, 'Přístupové oprávnění chybí nebo není platné.', headers={'WWW-Authenticate': 'Bearer'})


def playlist_permission(request: Request):
    _authorized(request, 'playlist')


def playlist_write_permission(request: Request):
    _authorized(request, 'playlist_write')


def audio_permission(request: Request):
    _authorized(request, 'audio')


def playback_permission(request: Request):
    _authorized(request, 'playback')


def news_permission(request: Request):
    _authorized(request, 'news')


def prompts_permission(request: Request):
    _authorized(request, 'prompts')


def news_write_permission(request: Request):
    _authorized(request, 'news_write')


def lyrics_permission(request: Request):
    _authorized(request, 'lyrics')


def lyrics_write_permission(request: Request):
    _authorized(request, 'lyrics_write')


def jobs_permission(request: Request):
    _authorized(request, 'jobs')


def jobs_write_permission(request: Request):
    _authorized(request, 'jobs_write')


def jobs_cancel_permission(request: Request):
    _authorized(request, 'jobs_cancel')


def tracks_permission(request: Request):
    _authorized(request, 'tracks')


def track_audio_permission(request: Request):
    _authorized(request, 'track_audio')


def tracks_write_permission(request: Request):
    _authorized(request, 'tracks_write')


def visual_permission(request: Request):
    _authorized(request, 'visual')


def scenes_permission(request: Request):
    _authorized(request, 'scenes')


def scenes_write_permission(request: Request):
    _authorized(request, 'scenes_write')


def stream_settings_permission(request: Request):
    _authorized(request, 'stream_settings')


def stream_settings_write_permission(request: Request):
    _authorized(request, 'stream_settings_write')


def obs_video_preview_permission(request: Request):
    _authorized(request, 'obs_video_preview')


def obs_video_write_permission(request: Request):
    _authorized(request, 'obs_video_write')


def visual_scene_id() -> str:
    configured = os.environ.get('NEWSRS_AGENT_VISUAL_SCENE_ID', '')
    try:
        if str(UUID(configured)) != configured: raise ValueError
    except (ValueError, AttributeError):
        raise HTTPException(503, 'Obrazová scéna není nastavena.') from None
    return configured


class LyricListItem(BaseModel):
    id: str
    title: str
    origin: Literal['manual', 'local_ai', 'cloud_ai', 'plugin', 'agent']
    revision_id: str
    status: Literal['draft', 'approved']
    source_count: int
    sources_current: bool


class AgentPromptRevision(RevisionView):
    prompt_id: str


class AgentUpdateDraft(stream_profiles.UpdateDraft):
    model_config = ConfigDict(json_schema_extra={'required': [*stream_profiles.Draft.model_fields, 'expected_revision']})

    @model_validator(mode='before')
    @classmethod
    def require_complete_draft(cls, value):
        if not isinstance(value, dict) or not set(stream_profiles.Draft.model_fields).issubset(value):
            raise ValueError('Pro změnu je nutný celý aktuální návrh.')
        return value


def _canonical_id(value: str):
    try:
        if str(UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, 'Neplatný identifikátor.') from None
    return value


@app.get('/api/v1/prompts', response_model=list[PromptView], dependencies=[Depends(prompts_permission)])
def read_prompts(response: Response, q: str = Query(default='', max_length=160),
                 limit: int = Query(default=10, ge=1, le=25), offset: int = Query(default=0, ge=0, le=1000000),
                 enabled: bool | None = None,
                 session: Session = Depends(session_for_request)):
    return list_prompt_views(response, q=q, offset=offset, limit=limit, enabled=enabled, session=session)


@app.get('/api/v1/prompts/{prompt_id}', response_model=PromptView, dependencies=[Depends(prompts_permission)])
def read_prompt(prompt_id: str, session: Session = Depends(session_for_request)):
    return prompt_view(session, get_template(session, _canonical_id(prompt_id)))


@app.get('/api/v1/prompts/{prompt_id}/revisions', response_model=list[AgentPromptRevision], dependencies=[Depends(prompts_permission)])
def read_prompt_revisions(prompt_id: str, limit: int = Query(default=10, ge=1, le=25),
                          offset: int = Query(default=0, ge=0, le=1000000),
                          session: Session = Depends(session_for_request)):
    prompt_id = _canonical_id(prompt_id)
    get_template(session, prompt_id)
    revisions = session.scalars(select(PromptRevision).where(PromptRevision.template_id == prompt_id)
                                .order_by(PromptRevision.sequence.desc()).offset(offset).limit(limit))
    return [AgentPromptRevision(**RevisionView.model_validate(revision).model_dump(), prompt_id=prompt_id)
            for revision in revisions]


@app.get('/api/v1/feeds', response_model=list[FeedView], dependencies=[Depends(news_permission)])
def read_feeds(limit: int = Query(default=25, ge=1, le=50), offset: int = Query(default=0, ge=0, le=1000000),
               session: Session = Depends(session_for_request)):
    return list(session.scalars(select(Feed).order_by(Feed.created_at, Feed.id).offset(offset).limit(limit)))


@app.get('/api/v1/articles', response_model=list[ArticleView], dependencies=[Depends(news_permission)])
def read_articles(limit: int = Query(default=10, ge=1, le=25), offset: int = Query(default=0, ge=0, le=1000000),
                  decision: DecisionFilter | None = None, q: str | None = Query(default=None, max_length=200),
                  feed_id: str | None = Query(default=None, max_length=36), current_only: bool = False,
                  session: Session = Depends(session_for_request)):
    if feed_id is not None:
        _canonical_id(feed_id)
    return list_articles(limit=limit, offset=offset, decision=decision, feed_id=feed_id, q=q, current_only=current_only, session=session)


@app.get('/api/v1/articles/{article_id}/decision-context', response_model=ArticleDecisionContext, dependencies=[Depends(news_permission)])
def read_article_decision_context(article_id: str, session: Session = Depends(session_for_request)):
    return read_context(_canonical_id(article_id), session)


@app.post('/api/v1/articles/{article_id}/decision', response_model=AgentDecisionResult, dependencies=[Depends(news_write_permission)])
def decide_article(article_id: str, data: AgentDecisionInput, session: Session = Depends(session_for_request)):
    return agent_decide(_canonical_id(article_id), data, session)


@app.get('/api/v1/lyrics', response_model=list[LyricListItem], dependencies=[Depends(lyrics_permission)])
def read_lyrics(limit: int = Query(default=10, ge=1, le=25), offset: int = Query(default=0, ge=0, le=1000000),
                status: Literal['draft', 'approved'] | None = None,
                q: str | None = Query(default=None, max_length=200), sources_current: bool = False,
                source_article_id: str | None = Query(default=None, min_length=1, max_length=36),
                session: Session = Depends(session_for_request)):
    if source_article_id is not None:
        _canonical_id(source_article_id)
    items = list_lyric_views(limit=limit, offset=offset, source_article_id=source_article_id,
                             status=status, q=q, sources_current=sources_current, session=session)
    result = []
    for item in items:
        result.append(LyricListItem(id=item.id, title=item.current.title, origin=item.origin, revision_id=item.current.id,
            status=item.current.status, source_count=len(item.sources), sources_current=item.sources_current))
    return result


@app.get('/api/v1/lyrics/{document_id}', response_model=LyricView, dependencies=[Depends(lyrics_permission)])
def read_lyric(document_id: str, session: Session = Depends(session_for_request)):
    _canonical_id(document_id)
    session.execute(text('BEGIN'))
    document = session.get(LyricDocument, document_id)
    if document is None:
        raise HTTPException(404, 'Text nebyl nalezen.')
    return lyric_view(session, document)


@app.get('/api/v1/lyrics/{document_id}/revisions', response_model=list[LyricRevisionView], dependencies=[Depends(lyrics_permission)])
def read_lyric_revisions(document_id: str, limit: int = Query(default=10, ge=1, le=25),
                         offset: int = Query(default=0, ge=0, le=1000000), session: Session = Depends(session_for_request)):
    _canonical_id(document_id)
    session.execute(text('BEGIN'))
    if session.get(LyricDocument, document_id) is None:
        raise HTTPException(404, 'Text nebyl nalezen.')
    revisions = session.scalars(select(LyricRevision).where(LyricRevision.document_id == document_id)
                                .order_by(LyricRevision.sequence.desc()).offset(offset).limit(limit))
    return [_revision_view(session, revision) for revision in revisions]


@app.post('/api/v1/lyrics', response_model=AgentLyricCreation, dependencies=[Depends(lyrics_write_permission)])
def create_agent_lyric(data: AgentLyricCreate, session: Session = Depends(session_for_request)):
    return agent_lyric_create(data, session)


@app.post('/api/v1/lyrics/{document_id}/revisions', response_model=AgentLyricUpdate, dependencies=[Depends(lyrics_write_permission)])
def edit_agent_lyric(document_id: str, data: AgentLyricEdit, session: Session = Depends(session_for_request)):
    return agent_lyric_edit(_canonical_id(document_id), data, session)


@app.get('/api/v1/jobs', response_model=list[MusicJobView], dependencies=[Depends(jobs_permission)])
def read_jobs(limit: int = Query(default=10, ge=1, le=25), offset: int = Query(default=0, ge=0, le=1000000),
              status: JobStatus | None = None, lyric_document_id: str | None = Query(default=None, min_length=1, max_length=36),
              session: Session = Depends(session_for_request)):
    return list_jobs(limit=limit, offset=offset, status=status, lyric_document_id=lyric_document_id, session=session)


@app.post('/api/v1/jobs', response_model=AgentJobCreation, dependencies=[Depends(jobs_write_permission)])
def create_agent_job(data: MusicRequest, session: Session = Depends(session_for_request)):
    return agent_job_create(data, session)


@app.get('/api/v1/jobs/{job_id}', response_model=MusicJobView, dependencies=[Depends(jobs_permission)])
def read_job(job_id: str, session: Session = Depends(session_for_request)):
    _canonical_id(job_id)
    job = session.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(404, 'Úloha nebyla nalezena.')
    return job_view(session, job)


@app.get('/api/v1/jobs/{job_id}/control-context', response_model=AgentJobContext, dependencies=[Depends(jobs_permission)])
def read_agent_job_context(job_id: str, session: Session = Depends(session_for_request)):
    return agent_job_context(_canonical_id(job_id), session)


@app.post('/api/v1/jobs/{job_id}/cancel', response_model=AgentJobCancellation, dependencies=[Depends(jobs_cancel_permission)])
def cancel_agent_job(job_id: str, data: AgentJobCancel):
    return agent_job_cancel(_canonical_id(job_id), data)


@app.post('/api/v1/jobs/{job_id}/retry', response_model=AgentJobRetryResult, dependencies=[Depends(jobs_write_permission)])
def retry_agent_job(job_id: str, data: AgentJobRetry, session: Session = Depends(session_for_request)):
    return agent_job_retry(_canonical_id(job_id), data, session)


@app.get('/api/v1/tracks', response_model=list[TrackListItem], dependencies=[Depends(tracks_permission)])
def read_agent_tracks(response: Response, limit: int = Query(default=10, ge=1, le=25),
                      offset: int = Query(default=0, ge=0, le=1000000),
                      q: str | None = Query(default=None, max_length=200),
                      status: Literal['draft', 'approved', 'rejected'] | None = None,
                      lyric_document_id: str | None = Query(default=None, max_length=36),
                      session: Session = Depends(session_for_request)):
    if lyric_document_id is not None:
        _canonical_id(lyric_document_id)
    rows = list_track_views(response, limit=limit, offset=offset, q=q, status=status,
                            playlist_eligible=False, artifact_id=None,
                            lyric_document_id=lyric_document_id, session=session)
    # Expose only review metadata, not effect settings, filesystem paths or audio.
    fields = TrackListItem.model_fields
    return [{key: row[key].isoformat() if key == 'created_at' else row[key] for key in fields} for row in rows]


@app.get('/api/v1/tracks/{artifact_id}/decision-context', response_model=TrackContext, dependencies=[Depends(tracks_permission)])
def read_agent_track_context(artifact_id: str, session: Session = Depends(session_for_request)):
    return agent_track_context(_canonical_id(artifact_id), session)


@app.post('/api/v1/tracks/{artifact_id}/decision', response_model=TrackDecisionResult, dependencies=[Depends(tracks_write_permission)])
def decide_agent_track(artifact_id: str, data: TrackDecisionInput, session: Session = Depends(session_for_request)):
    return agent_track_decide(_canonical_id(artifact_id), data, session)


@app.api_route('/api/v1/tracks/{artifact_id}/audio', methods=['GET', 'HEAD'], dependencies=[Depends(track_audio_permission)])
def read_agent_track_audio(artifact_id: str, request: Request, session: Session = Depends(session_for_request)):
    return stream_track(_canonical_id(artifact_id), request, session)


@app.get('/api/v1/stream-profiles/capabilities', dependencies=[Depends(stream_settings_permission)])
def agent_stream_capabilities():
    return stream_profiles.capabilities()


@app.get('/api/v1/stream-profiles', dependencies=[Depends(stream_settings_permission)])
def agent_stream_profiles(limit: int = Query(default=25, ge=1, le=50), offset: int = Query(default=0, ge=0, le=1000000),
                          session: Session = Depends(session_for_request)):
    return stream_profiles.list_profiles(limit=limit, offset=offset, session=session)


@app.get('/api/v1/stream-profiles/{profile_id}', dependencies=[Depends(stream_settings_permission)])
def agent_stream_profile(profile_id: str, session: Session = Depends(session_for_request)):
    _canonical_id(profile_id)
    return stream_profiles._current(session, profile_id)


@app.get('/api/v1/stream-profiles/{profile_id}/validation', dependencies=[Depends(stream_settings_permission)])
def agent_validate_stream_profile(profile_id: str, session: Session = Depends(session_for_request)):
    _canonical_id(profile_id)
    session.execute(text('BEGIN'))
    current = stream_profiles._current(session, profile_id)
    return {'profile_id': current['id'], 'revision': current['revision'],
            'validation': stream_profiles.inspect_draft(stream_profiles.Draft.model_validate(current['draft']))}


@app.post('/api/v1/stream-profiles', status_code=201, dependencies=[Depends(stream_settings_write_permission)])
def agent_create_stream_profile(draft: stream_profiles.Draft, session: Session = Depends(session_for_request)):
    return stream_profiles.create_profile(draft, session)


@app.put('/api/v1/stream-profiles/{profile_id}', dependencies=[Depends(stream_settings_write_permission)])
def agent_update_stream_profile(profile_id: str, draft: AgentUpdateDraft,
                                session: Session = Depends(session_for_request)):
    _canonical_id(profile_id)
    return stream_profiles.update_profile(profile_id, draft, session)


@app.post('/api/v1/stream-profiles/{profile_id}/obs-video/preview', dependencies=[Depends(obs_video_preview_permission)])
async def agent_preview_obs_video(profile_id: str, data: agent_obs_video.PreviewRequest, request: Request,
                                  response: Response, session: Session = Depends(session_for_request)):
    _canonical_id(profile_id)
    return await agent_obs_video.preview(profile_id, data, request, response, session)


@app.post('/api/v1/stream-profiles/obs-video/apply', dependencies=[Depends(obs_video_write_permission)])
async def agent_apply_obs_video(data: agent_obs_video.ApplyRequest, request: Request, response: Response,
                                session: Session = Depends(session_for_request)):
    return await agent_obs_video.apply(data, request, response, session)


@app.get('/api/v1/playlist', dependencies=[Depends(playlist_permission)])
def read_playlist(response: Response, session: Session = Depends(session_for_request)):
    return get_playlist(response, session)


@app.get('/api/v1/playlist/rules', dependencies=[Depends(playlist_permission)])
def read_playlist_rules(response: Response, session: Session = Depends(session_for_request)):
    return get_rules(response, session)


@app.post('/api/v1/playback/lease/acquire', dependencies=[Depends(playback_permission)])
def agent_acquire_playback(response: Response, session: Session = Depends(session_for_request)):
    return acquire_playback(response, session)


@app.post('/api/v1/playback/lease/heartbeat', dependencies=[Depends(playback_permission)])
def agent_heartbeat_playback(data: PlaybackReport, response: Response, session: Session = Depends(session_for_request)):
    if data.play_id is not None:
        raise HTTPException(422, 'Toto oprávnění nezapisuje historii přehrávání.')
    return heartbeat_playback(data, response, session)


@app.post('/api/v1/playback/lease/release', dependencies=[Depends(playback_permission)])
def agent_release_playback(data: LeaseRequest, response: Response, session: Session = Depends(session_for_request)):
    return release_playback(data, response, session)


class PlaylistChangeResult(BaseModel):
    revision: int
    changed: bool


@app.post('/api/v1/playlist/entries', response_model=PlaylistChangeResult, dependencies=[Depends(playlist_write_permission)])
def agent_add_entry(data: AddEntry, session: Session = Depends(session_for_request)):
    _canonical_id(data.artifact_id)
    result = _add_entry(data, session, agent=True)
    return PlaylistChangeResult(revision=result['revision'], changed=True)


@app.post('/api/v1/playlist/entries/{entry_id}/remove', response_model=PlaylistChangeResult, dependencies=[Depends(playlist_write_permission)])
def agent_remove_entry(entry_id: str, data: ExpectedRevision, session: Session = Depends(session_for_request)):
    _canonical_id(entry_id)
    result = _remove_entry(entry_id, data, session, agent=True)
    return PlaylistChangeResult(revision=result['revision'], changed=True)


@app.put('/api/v1/playlist/order', response_model=PlaylistChangeResult, dependencies=[Depends(playlist_write_permission)])
def agent_reorder(data: Reorder, session: Session = Depends(session_for_request)):
    for entry_id in data.entry_ids:
        _canonical_id(entry_id)
    result = _reorder(data, session, agent=True)
    return PlaylistChangeResult(revision=result['revision'], changed=result['revision'] != data.expected_revision)


@app.api_route('/api/v1/playlist/entries/{entry_id}/audio', methods=['GET', 'HEAD'], dependencies=[Depends(audio_permission)])
def read_audio(entry_id: str, request: Request, session: Session = Depends(session_for_request)):
    return playlist_audio(entry_id, request, session)


@app.get('/api/v1/scenes', response_model=list[SceneView], dependencies=[Depends(scenes_permission)])
def read_scenes(limit: int = Query(default=10, ge=1, le=25), offset: int = Query(default=0, ge=0, le=1000000),
                q: str = Query(default='', max_length=200), session: Session = Depends(session_for_request)):
    return list_visual_scenes(limit=limit, offset=offset, q=q, session=session)


@app.get('/api/v1/scenes/{scene_id}', response_model=SceneView, dependencies=[Depends(scenes_permission)])
def read_scene_for_agent(scene_id: str, session: Session = Depends(session_for_request)):
    _canonical_id(scene_id)
    session.execute(text('BEGIN'))
    return _scene(session, scene_id)


@app.get('/api/v1/scenes/{scene_id}/revisions', response_model=list[SceneRevisionView], dependencies=[Depends(scenes_permission)])
def read_scene_revisions_for_agent(scene_id: str, limit: int = Query(default=10, ge=1, le=25),
                                   offset: int = Query(default=0, ge=0, le=1000000),
                                   session: Session = Depends(session_for_request)):
    _canonical_id(scene_id)
    session.execute(text('BEGIN'))
    if not session.execute(text('SELECT 1 FROM visual_scenes WHERE id=:id'), {'id': scene_id}).first():
        raise HTTPException(404, 'Scéna nebyla nalezena.')
    return [dict(row) for row in session.execute(text('''SELECT r.scene_id,r.sequence,r.name,r.created_at,
        CASE WHEN a.scene_id IS NULL THEN 'unknown' ELSE 'agent' END AS origin
        FROM visual_scene_revisions r LEFT JOIN visual_scene_agent_revisions a
        ON a.scene_id=r.scene_id AND a.sequence=r.sequence WHERE r.scene_id=:id
        ORDER BY r.sequence DESC LIMIT :limit OFFSET :offset'''),
        {'id': scene_id, 'limit': limit, 'offset': offset}).mappings()]


@app.get('/api/v1/scenes/{scene_id}/revisions/{revision}', response_model=SceneRevisionDetail, dependencies=[Depends(scenes_permission)])
def read_scene_revision_for_agent(scene_id: str, revision: int = ApiPath(ge=1, le=1000001),
                                  session: Session = Depends(session_for_request)):
    _canonical_id(scene_id)
    session.execute(text('BEGIN'))
    return _scene_revision_detail(session, scene_id, revision)


@app.post('/api/v1/scenes/{scene_id}', status_code=201, response_model=SceneView, dependencies=[Depends(scenes_write_permission)])
def create_scene_for_agent(scene_id: str, data: AgentSceneCreate, session: Session = Depends(session_for_request)):
    _canonical_id(scene_id)
    return _create_scene(SceneInput.model_validate(data.model_dump(exclude={'confirmed'})), scene_id, session, agent=True)


@app.put('/api/v1/scenes/{scene_id}', response_model=SceneView, dependencies=[Depends(scenes_write_permission)])
def update_scene_for_agent(scene_id: str, data: AgentSceneUpdate, session: Session = Depends(session_for_request)):
    _canonical_id(scene_id)
    return _update_scene(scene_id, SceneUpdate.model_validate(data.model_dump(exclude={'confirmed'})), session, agent=True)


@app.get('/api/v1/visual/scenes/{scene_id}', dependencies=[Depends(visual_permission)])
def read_visual_scene(scene_id: str, session: Session = Depends(session_for_request)):
    configured = visual_scene_id()
    if scene_id != configured: raise HTTPException(404, 'Scéna nebyla nalezena.')
    session.execute(text('BEGIN'))
    return _scene(session, configured)


@app.api_route('/api/v1/visual/assets/{asset_id}/content', methods=['GET', 'HEAD'], dependencies=[Depends(visual_permission)])
def read_visual_asset(asset_id: str, request: Request, session: Session = Depends(session_for_request)):
    configured = visual_scene_id()
    _canonical_id(asset_id)
    session.execute(text('BEGIN'))
    belongs = session.execute(text('''SELECT 1 FROM visual_scenes s JOIN visual_scene_items i
        ON i.scene_id=s.id AND i.sequence=s.current_revision WHERE s.id=:scene AND i.asset_id=:asset
        UNION ALL SELECT 1 FROM visual_scenes s JOIN visual_scene_overlays o
        ON o.scene_id=s.id AND o.sequence=s.current_revision WHERE s.id=:scene AND o.asset_id=:asset LIMIT 1'''),
        {'scene': configured, 'asset': asset_id}).first()
    if not belongs: raise HTTPException(404, 'Médium není součástí scény.')
    result = asset_content(asset_id, request, session)
    session.rollback()
    if request.method == 'HEAD':
        os.close(result.fd)
        return Response(status_code=result.status_code, headers=dict(result.headers))
    return result


@app.get('/api/v1/playback/lease/current', dependencies=[Depends(visual_permission)])
def read_visual_current(response: Response, session: Session = Depends(session_for_request)):
    visual_scene_id()
    allow = os.environ.get('NEWSRS_AGENT_VISUAL_NOW_PLAYING', '0')
    if allow not in ('0', '1'): raise HTTPException(503, 'Zobrazení skladby není správně nastaveno.')
    return current_report(response, session) if allow == '1' else {'reported': None}


if __name__ == '__main__':
    import argparse
    import secrets
    import uvicorn
    parser = argparse.ArgumentParser(description='Oddělené lokální API pro playlist a schválené audio.')
    parser.add_argument('--generate-token', action='store_true', help='Vygenerovat nový náhodný token na standardní výstup a skončit.')
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument('--port', type=int, default=18766, help='Místní port (výchozí 18766).')
    transport.add_argument('--unix', action='store_true', help='Místo TCP vytvořit soukromý unixový socket.')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('Port musí být mezi 1 a 65535.')
    if args.generate_token and args.unix:
        parser.error('Generování tokenu nelze kombinovat se socketem.')
    if args.generate_token:
        print(secrets.token_urlsafe(32))
    elif args.unix:
        if not sys.platform.startswith('linux'):
            parser.error('Unixový režim je zatím podporován pouze na Linuxu.')
        # Never bind over a caller-supplied path or an existing socket.
        with tempfile.TemporaryDirectory(prefix='newsrs-audio-') as directory:
            path = Path(directory) / 'audio.sock'
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(path))
                os.chmod(path, 0o600)
                listener.listen(16)
                app.state.unix_listener = True
                print(str(path), flush=True)
                config = uvicorn.Config(app, proxy_headers=False, access_log=False, log_level='warning')
                # Uvicorn re-raises captured SIGTERM after shutting down; keep
                # it from bypassing the temporary-directory cleanup.
                previous = signal.signal(signal.SIGTERM, lambda _signal, _frame: None)
                try:
                    try:
                        uvicorn.Server(config).run(sockets=[listener])
                    except KeyboardInterrupt:
                        pass
                finally:
                    signal.signal(signal.SIGTERM, previous)
    else:
        uvicorn.run(app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False)
