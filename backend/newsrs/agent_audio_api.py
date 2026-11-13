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
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from newsrs.feeds import FeedView, session_for_request
from newsrs import selection_rules, feed_conflicts, agent_feed_context, agent_feed_create, agent_feed_update, agent_feed_rule, agent_feed_refresh, agent_feed_delete, agent_opml, agent_feed_conflict, agent_local_control, agent_local_start, agent_local_m3u, agent_hls_status, agent_hls_control, agent_model_status, agent_model_selection, agent_model_verify, agent_music_start, agent_visual_assets
from newsrs.prompts import (PromptCreate, RevisionCreate, PromptView, RevisionView, get_template,
                            view as prompt_view, list_prompts as list_prompt_views, revise_prompt, preview_prompt, PreviewInput, PreviewView)
from newsrs import music_styles
from newsrs import agent_orphan_results, agent_orphan_snapshot, agent_music_work_links, agent_work_link_cleanup, orphan_results
from newsrs import obs_metrics
from newsrs import creation_sets, creation_set_export, creation_set_import
from newsrs import agent_library_creation
from newsrs import agent_library_edit
from newsrs import agent_review, agent_playlist_rules, agent_prompt_metadata, agent_prompt_creation, agent_obs_status, agent_article_review, agent_playlist_changes
from newsrs import agent_obs_output, agent_obs_vst, agent_obs_vst_control
from newsrs import agent_obs_scene_create, agent_obs_scene_create_review
from newsrs.obs_status import CheckInput as ObsCheckInput, ObsProblem
from newsrs import agent_lyric_review
from newsrs import lyric_generation
from newsrs.articles import ArticleView, DecisionFilter, list_articles
from newsrs.agent_articles import AgentDecisionInput, AgentDecisionResult, ArticleDecisionContext, read_context, decide as agent_decide
from newsrs import agent_article_history
from newsrs.lyrics import LyricView, LyricRevisionView, GenerationInputView, generation_input as lyric_generation_input, _view as lyric_view, _revision_view, list_lyrics as list_lyric_views
from newsrs.agent_lyrics import AgentLyricCreate, AgentLyricEdit, AgentLyricCreation, AgentLyricUpdate, AgentLyricCreationReceipt, create as agent_lyric_create, edit as agent_lyric_edit, creation_receipt as lyric_creation_receipt
from newsrs.agent_lyric_edit import EditRequest as RecoverableLyricEdit, EditReceipt as LyricEditReceipt, edit as recoverable_lyric_edit, get as get_lyric_edit_receipt
from newsrs.agent_jobs import AgentJobCreation, AgentJobContext, AgentJobCancel, AgentJobCancelRequest, AgentJobCancellation, AgentJobCancellationReceipt, AgentJobRetry, AgentJobRetryResult, AgentJobEvent, create as agent_job_create, context as agent_job_context, event as agent_job_event, cancel as agent_job_cancel, cancel_recoverable as agent_job_cancel_recoverable, cancellation_receipt as agent_job_cancellation_receipt, retry as agent_job_retry
from newsrs.agent_tracks import TrackListItem, TrackContext, TrackDecisionInput, TrackDecisionResult, context as agent_track_context, decide as agent_track_decide
from newsrs.models import Feed, GenerationJob, LyricDocument, LyricRevision, PromptRevision, PromptTemplate
from newsrs.music_api import JobStatus, MusicJobView, MusicJobInputView, MusicJobRequestLookup, MusicRequest, MusicQueueActiveView, MusicQueueNextView, _view as job_view, list_jobs, active_jobs, next_job, job_input, get_job_by_request
from newsrs.tracks import stream_track, list_tracks as list_track_views
from newsrs.playlist import (AddEntry, ExpectedRevision, Reorder, get_playlist, get_rules, preview_playlist,
                             playlist_audio, _add_entry, _remove_entry, _reorder)
from newsrs.agent_playlist_views import PlaylistPreviewView
from newsrs.playback_lease import (LeaseRequest, PlaybackReport, acquire as acquire_playback,
                                   heartbeat as heartbeat_playback, release as release_playback, current_report, local_status)
from newsrs.visual_media import _scene, _scene_revision_detail, asset_content, list_scenes as list_visual_scenes, _create_scene, _update_scene, SceneInput, SceneUpdate
from newsrs.agent_scenes import SceneView, SceneRevisionView, SceneRevisionDetail, AgentSceneCreate, AgentSceneUpdate
from newsrs import agent_obs_video, stream_profiles, agent_stream_history
from newsrs import agent_obs_video_review, agent_visual_bridge_status, agent_visual_control, agent_visual_control_api, agent_model_removal_context, agent_model_removal, agent_model_removal_api
from newsrs import agent_stream_control
from newsrs import agent_scene_control
from newsrs import agent_scene_library
from newsrs import agent_pending_summary
from newsrs import agent_obs_sync
from newsrs import agent_statistics, agent_platform_support, workflow_status, activity, alerts, alert_history, obs_alert_history, live_alert_history
from newsrs import agent_backup_catalog, agent_backup_bytes, agent_backup_create, agent_backup_verify, agent_backup_restore, agent_backup_leftovers, agent_backup_cleanup, agent_backup_upload
from newsrs import agent_backup_upload_evidence
from newsrs import agent_dataset_journal, agent_dataset_bridge
from newsrs import agent_plugin_journal, agent_plugin_bridge
from newsrs import agent_model_license
from newsrs import agent_model_transfer_journal, agent_model_transfer_bridge, agent_provider_status
from newsrs import access_events, agent_access_history
from newsrs import agent_sessions
from newsrs import agent_provider_changes, agent_provider_changes_api
from newsrs import agent_vst3_inventory
from newsrs import agent_alert_settings, agent_prompt_transfer
from newsrs import agent_visual_import
from newsrs import agent_visual_delete
from newsrs import agent_vst3_settings
from newsrs import agent_vst3_scan
from newsrs import agent_vst3_render
from newsrs import agent_vst3_recovery
from newsrs import agent_vst3_preview, agent_acestep_settings, agent_acestep_journal, agent_acestep_dispatch

app = FastAPI(title='NewsRS local agent audio', docs_url=None, redoc_url=None, openapi_url=None)
from newsrs.agent_manual_transfer_cancel_agent_api import router as manual_transfer_cancel_router
app.include_router(manual_transfer_cancel_router)
from newsrs.agent_model_partial_discard_agent_api import router as model_partial_discard_router
app.include_router(model_partial_discard_router)
from newsrs.agent_engine_import_agent_api import router as engine_import_router
app.include_router(engine_import_router)
from newsrs.agent_vst3_snapshot_delete_agent_api import router as vst3_snapshot_delete_router
app.include_router(vst3_snapshot_delete_router)
from newsrs.agent_vst3_live_check_agent_api import router as vst3_live_check_router
app.include_router(vst3_live_check_router)
app.state.unix_listener = False
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]'])
TOKEN_PATTERN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
TOKENS = {'playlist': 'NEWSRS_AGENT_PLAYLIST_TOKEN', 'audio': 'NEWSRS_AGENT_AUDIO_TOKEN',
          'news': 'NEWSRS_AGENT_NEWS_TOKEN', 'lyrics': 'NEWSRS_AGENT_LYRICS_TOKEN', 'jobs': 'NEWSRS_AGENT_JOBS_TOKEN',
          'feeds_write': 'NEWSRS_AGENT_FEEDS_WRITE_TOKEN',
          'feed_rules_write': 'NEWSRS_AGENT_FEED_RULES_WRITE_TOKEN',
          'feed_refresh': 'NEWSRS_AGENT_FEED_REFRESH_TOKEN',
          'feed_delete': 'NEWSRS_AGENT_FEED_DELETE_TOKEN',
          'opml_read': 'NEWSRS_AGENT_OPML_READ_TOKEN',
          'opml_write': 'NEWSRS_AGENT_OPML_WRITE_TOKEN',
          'feed_conflict_write': 'NEWSRS_AGENT_FEED_CONFLICT_WRITE_TOKEN',
          'news_write': 'NEWSRS_AGENT_NEWS_WRITE_TOKEN', 'lyrics_write': 'NEWSRS_AGENT_LYRICS_WRITE_TOKEN',
          'lyrics_review': 'NEWSRS_AGENT_LYRICS_REVIEW_TOKEN', 'lyrics_approve': 'NEWSRS_AGENT_LYRICS_APPROVE_TOKEN',
          'jobs_write': 'NEWSRS_AGENT_JOBS_WRITE_TOKEN', 'jobs_cancel': 'NEWSRS_AGENT_JOBS_CANCEL_TOKEN',
          'jobs_input': 'NEWSRS_AGENT_JOBS_INPUT_TOKEN',
          'tracks': 'NEWSRS_AGENT_TRACKS_TOKEN', 'track_audio': 'NEWSRS_AGENT_TRACK_AUDIO_TOKEN',
          'tracks_write': 'NEWSRS_AGENT_TRACKS_WRITE_TOKEN',
          'tracks_review': 'NEWSRS_AGENT_TRACKS_REVIEW_TOKEN',
          'playlist_rules_write': 'NEWSRS_AGENT_PLAYLIST_RULES_WRITE_TOKEN',
          'playlist_write': 'NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', 'visual': 'NEWSRS_AGENT_VISUAL_TOKEN',
          'scenes': 'NEWSRS_AGENT_SCENES_TOKEN',
          'prompt_transfer_read': 'NEWSRS_AGENT_PROMPT_TRANSFER_READ_TOKEN',
          'prompt_transfer_write': 'NEWSRS_AGENT_PROMPT_TRANSFER_WRITE_TOKEN',
          'prompts': 'NEWSRS_AGENT_PROMPTS_TOKEN',
          'prompts_write': 'NEWSRS_AGENT_PROMPTS_WRITE_TOKEN',
          'prompts_preview': 'NEWSRS_AGENT_PROMPTS_PREVIEW_TOKEN',
          'music_styles': 'NEWSRS_AGENT_MUSIC_STYLES_TOKEN',
          'music_styles_write': 'NEWSRS_AGENT_MUSIC_STYLES_WRITE_TOKEN',
          'obs_metrics': 'NEWSRS_AGENT_OBS_METRICS_TOKEN',
          'obs_status': 'NEWSRS_AGENT_OBS_STATUS_TOKEN',
          'obs_direct_status': 'NEWSRS_AGENT_OBS_DIRECT_STATUS_TOKEN',
          'obs_output_read': 'NEWSRS_AGENT_OBS_OUTPUT_READ_TOKEN',
          'obs_vst_read': 'NEWSRS_AGENT_OBS_VST_READ_TOKEN',
          'obs_vst_write': 'NEWSRS_AGENT_OBS_VST_WRITE_TOKEN',
          'obs_vst_dialog': 'NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN',
          'obs_scene_create_read': 'NEWSRS_AGENT_OBS_SCENE_CREATE_READ_TOKEN',
          'obs_scene_create_write': 'NEWSRS_AGENT_OBS_SCENE_CREATE_WRITE_TOKEN',
          'creation_sets': 'NEWSRS_AGENT_CREATION_SETS_TOKEN',
          'creation_sets_write': 'NEWSRS_AGENT_CREATION_SETS_WRITE_TOKEN',
          'creation_sets_preview': 'NEWSRS_AGENT_CREATION_SETS_PREVIEW_TOKEN',
          'creation_set_transfer_read': 'NEWSRS_AGENT_CREATION_SET_TRANSFER_READ_TOKEN',
          'creation_set_transfer_write': 'NEWSRS_AGENT_CREATION_SET_TRANSFER_WRITE_TOKEN',
          'text_generation_read': 'NEWSRS_AGENT_TEXT_GENERATION_READ_TOKEN',
          'text_generation_input': 'NEWSRS_AGENT_TEXT_GENERATION_INPUT_TOKEN',
          'text_generation_local': 'NEWSRS_AGENT_TEXT_GENERATION_LOCAL_TOKEN',
          'text_generation_cloud': 'NEWSRS_AGENT_TEXT_GENERATION_CLOUD_TOKEN',
          'text_generation_plugin': 'NEWSRS_AGENT_TEXT_GENERATION_PLUGIN_TOKEN',
          'text_generation_plugin_read': 'NEWSRS_AGENT_TEXT_GENERATION_PLUGIN_READ_TOKEN',
          'scenes_write': 'NEWSRS_AGENT_SCENES_WRITE_TOKEN',
          'playback': 'NEWSRS_AGENT_PLAYBACK_TOKEN',
          'playback_read': 'NEWSRS_AGENT_PLAYBACK_READ_TOKEN',
          'local_control': 'NEWSRS_AGENT_LOCAL_CONTROL_TOKEN',
          'local_m3u': 'NEWSRS_AGENT_LOCAL_M3U_TOKEN',
          'visual_assets_read': 'NEWSRS_AGENT_VISUAL_ASSETS_READ_TOKEN',
          'visual_assets_bytes': 'NEWSRS_AGENT_VISUAL_ASSETS_BYTES_TOKEN',
          'visual_import_read': 'NEWSRS_AGENT_VISUAL_IMPORT_READ_TOKEN',
          'visual_import_write': 'NEWSRS_AGENT_VISUAL_IMPORT_WRITE_TOKEN',
          'visual_delete_read': 'NEWSRS_AGENT_VISUAL_DELETE_READ_TOKEN',
          'visual_delete_write': 'NEWSRS_AGENT_VISUAL_DELETE_WRITE_TOKEN',
          'vst3_settings_read': 'NEWSRS_AGENT_VST3_SETTINGS_READ_TOKEN',
          'vst3_settings_create': 'NEWSRS_AGENT_VST3_SETTINGS_CREATE_TOKEN',
          'vst3_settings_delete': 'NEWSRS_AGENT_VST3_SETTINGS_DELETE_TOKEN',
          'vst3_scan_read': 'NEWSRS_AGENT_VST3_SCAN_READ_TOKEN',
          'vst3_scan_inspect': 'NEWSRS_AGENT_VST3_SCAN_INSPECT_TOKEN',
          'vst3_scan_execute': 'NEWSRS_AGENT_VST3_SCAN_EXECUTE_TOKEN',
          'vst3_render_read': 'NEWSRS_AGENT_VST3_RENDER_READ_TOKEN',
          'vst3_render_execute': 'NEWSRS_AGENT_VST3_RENDER_EXECUTE_TOKEN',
          'vst3_recovery_read': 'NEWSRS_AGENT_VST3_RECOVERY_READ_TOKEN',
          'vst3_recover': 'NEWSRS_AGENT_VST3_RECOVER_TOKEN',
          'vst3_discard': 'NEWSRS_AGENT_VST3_DISCARD_TOKEN',
          'vst3_preview_read': 'NEWSRS_AGENT_VST3_PREVIEW_READ_TOKEN',
          'vst3_preview_execute': 'NEWSRS_AGENT_VST3_PREVIEW_EXECUTE_TOKEN',
          'vst3_preview_audio': 'NEWSRS_AGENT_VST3_PREVIEW_AUDIO_TOKEN',
          'vst3_preview_cleanup': 'NEWSRS_AGENT_VST3_PREVIEW_CLEANUP_TOKEN',
          'acestep_settings_read': 'NEWSRS_AGENT_ACESTEP_SETTINGS_READ_TOKEN',
          'acestep_settings_write': 'NEWSRS_AGENT_ACESTEP_SETTINGS_WRITE_TOKEN',
          'models_read': 'NEWSRS_AGENT_MODELS_READ_TOKEN',
          'models_write': 'NEWSRS_AGENT_MODELS_WRITE_TOKEN',
          'models_verify': 'NEWSRS_AGENT_MODELS_VERIFY_TOKEN',
          'models_license_request': 'NEWSRS_AGENT_MODELS_LICENSE_REQUEST_TOKEN',
          'model_transfer_read': 'NEWSRS_AGENT_MODEL_TRANSFER_READ_TOKEN',
          'model_download': 'NEWSRS_AGENT_MODEL_DOWNLOAD_TOKEN',
          'model_import': 'NEWSRS_AGENT_MODEL_IMPORT_TOKEN',
          'model_transfer_cancel': 'NEWSRS_AGENT_MODEL_TRANSFER_CANCEL_TOKEN',
          'provider_status': 'NEWSRS_AGENT_PROVIDER_STATUS_TOKEN',
          'music_start_read': 'NEWSRS_AGENT_MUSIC_START_READ_TOKEN',
          'music_start': 'NEWSRS_AGENT_MUSIC_START_TOKEN',
          'hls_status': 'NEWSRS_AGENT_HLS_STATUS_TOKEN',
          'visual_bridge_status': 'NEWSRS_AGENT_VISUAL_BRIDGE_STATUS_TOKEN',
          'visual_bridge_start': 'NEWSRS_AGENT_VISUAL_BRIDGE_START_TOKEN',
          'visual_bridge_stop': 'NEWSRS_AGENT_VISUAL_BRIDGE_STOP_TOKEN',
          'model_removal_read': 'NEWSRS_AGENT_MODEL_REMOVAL_READ_TOKEN',
          'model_removal_write': 'NEWSRS_AGENT_MODEL_REMOVAL_WRITE_TOKEN',
          'session_read': 'NEWSRS_AGENT_SESSION_READ_TOKEN',
          'session_revoke': 'NEWSRS_AGENT_SESSION_REVOKE_TOKEN',
          'provider_credential_save': 'NEWSRS_AGENT_PROVIDER_CREDENTIAL_SAVE_TOKEN',
          'provider_credential_delete': 'NEWSRS_AGENT_PROVIDER_CREDENTIAL_DELETE_TOKEN',
          'manual_transfer_read': 'NEWSRS_AGENT_MANUAL_TRANSFER_READ_TOKEN',
          'manual_transfer_cancel': 'NEWSRS_AGENT_MANUAL_TRANSFER_CANCEL_TOKEN',
          'model_partial_read': 'NEWSRS_AGENT_MODEL_PARTIAL_READ_TOKEN',
          'model_partial_discard': 'NEWSRS_AGENT_MODEL_PARTIAL_DISCARD_TOKEN',
          'engine_import_read': 'NEWSRS_AGENT_ENGINE_IMPORT_READ_TOKEN',
          'engine_import': 'NEWSRS_AGENT_ENGINE_IMPORT_TOKEN',
          'vst3_snapshot_delete': 'NEWSRS_AGENT_VST3_SNAPSHOT_DELETE_TOKEN',
          'vst3_live_check_read': 'NEWSRS_AGENT_VST3_LIVE_CHECK_READ_TOKEN',
          'vst3_live_check_execute': 'NEWSRS_AGENT_VST3_LIVE_CHECK_EXECUTE_TOKEN',
          'vst3_status': 'NEWSRS_AGENT_VST3_STATUS_TOKEN',
          'vst3_snapshot_read': 'NEWSRS_AGENT_VST3_SNAPSHOT_READ_TOKEN',
          'hls_start': 'NEWSRS_AGENT_HLS_START_TOKEN',
          'hls_stop': 'NEWSRS_AGENT_HLS_STOP_TOKEN',
          'hls_skip': 'NEWSRS_AGENT_HLS_SKIP_TOKEN',
          'hls_effect': 'NEWSRS_AGENT_HLS_EFFECT_TOKEN',
          'stream_settings': 'NEWSRS_AGENT_STREAM_SETTINGS_TOKEN',
          'stream_settings_write': 'NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN',
          'obs_video_preview': 'NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN',
          'obs_stream_preview': 'NEWSRS_AGENT_OBS_STREAM_PREVIEW_TOKEN',
          'obs_stream_start': 'NEWSRS_AGENT_OBS_STREAM_START_TOKEN',
          'obs_stream_stop': 'NEWSRS_AGENT_OBS_STREAM_STOP_TOKEN',
          'obs_scene_preview': 'NEWSRS_AGENT_OBS_SCENE_PREVIEW_TOKEN',
          'obs_scene_switch': 'NEWSRS_AGENT_OBS_SCENE_SWITCH_TOKEN',
          'obs_scene_audio': 'NEWSRS_AGENT_OBS_SCENE_AUDIO_TOKEN',
          'obs_scene_visual': 'NEWSRS_AGENT_OBS_SCENE_VISUAL_TOKEN',
          'obs_sync_preview': 'NEWSRS_AGENT_OBS_SYNC_PREVIEW_TOKEN',
          'obs_sync_write': 'NEWSRS_AGENT_OBS_SYNC_WRITE_TOKEN',
          'workflow': 'NEWSRS_AGENT_WORKFLOW_TOKEN',
          'activity': 'NEWSRS_AGENT_ACTIVITY_TOKEN',
          'access_history': 'NEWSRS_AGENT_ACCESS_HISTORY_TOKEN',
          'system_metrics': 'NEWSRS_AGENT_SYSTEM_METRICS_TOKEN',
          'backup_catalog': 'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN',
          'orphan_results_read': 'NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN',
          'orphan_results_audio': 'NEWSRS_AGENT_ORPHAN_RESULTS_AUDIO_TOKEN',
          'work_link_cleanup_write': 'NEWSRS_AGENT_WORK_LINK_CLEANUP_WRITE_TOKEN',
          'backup_bytes': 'NEWSRS_AGENT_BACKUP_BYTES_TOKEN',
          'backup_create': 'NEWSRS_AGENT_BACKUP_CREATE_TOKEN',
          'backup_cleanup_write': 'NEWSRS_AGENT_BACKUP_CLEANUP_WRITE_TOKEN',
          'backup_upload_write': 'NEWSRS_AGENT_BACKUP_UPLOAD_WRITE_TOKEN',
          'backup_verify': 'NEWSRS_AGENT_BACKUP_VERIFY_TOKEN',
          'backup_restore': 'NEWSRS_AGENT_BACKUP_RESTORE_TOKEN',
          'dataset_selection_read': 'NEWSRS_AGENT_DATASET_SELECTION_READ_TOKEN',
          'dataset_selection_write': 'NEWSRS_AGENT_DATASET_SELECTION_WRITE_TOKEN',
          'plugin_registry_read': 'NEWSRS_AGENT_PLUGIN_REGISTRY_READ_TOKEN',
          'plugin_inspect': 'NEWSRS_AGENT_PLUGIN_INSPECT_TOKEN',
          'plugin_registry_write': 'NEWSRS_AGENT_PLUGIN_REGISTRY_WRITE_TOKEN',
          'alerts_read': 'NEWSRS_AGENT_ALERTS_READ_TOKEN',
          'alerts_write': 'NEWSRS_AGENT_ALERTS_WRITE_TOKEN',
          'obs_monitor_write': 'NEWSRS_AGENT_OBS_MONITOR_WRITE_TOKEN',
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
    if request.method == 'PUT' and re.fullmatch(r'/api/v1/visual-imports/[^/]+/part', request.url.path):
        try:
            _authorized(request, 'visual_import_write')
        except HTTPException as error:
            return JSONResponse(status_code=error.status_code, content={'detail': error.detail}, headers={'Cache-Control': 'no-store'})
        # Limit the body while streaming, including requests without Content-Length.
        limit = 4 * ((agent_visual_import.CHUNK + 2) // 3) + 4096
        pieces = []; length = 0
        async for block in request.stream():
            length += len(block)
            if length > limit:
                return JSONResponse(status_code=413, content={'detail': 'Část souboru je příliš velká.'}, headers={'Cache-Control': 'no-store'})
            pieces.append(block)
        request._body = b''.join(pieces)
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


@app.get('/api/v1/permission-check/{scope}')
def check_permission(scope: str, request: Request):
    """Check one bearer token using the same policy as the protected routes."""
    if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,63}', scope) or scope.lower() not in TOKENS:
        raise HTTPException(404, 'Oprávnění není dostupné.')
    _authorized(request, scope.lower())
    return {'scope':scope, 'authorized':True}


def playlist_permission(request: Request):
    _authorized(request, 'playlist')


def prompt_transfer_read_permission(request: Request):
    _authorized(request, 'prompt_transfer_read')


def prompt_transfer_write_permission(request: Request):
    _authorized(request, 'prompt_transfer_write')


def feed_conflict_write_permission(request: Request):
    _authorized(request, 'feed_conflict_write')


def opml_read_permission(request: Request):
    _authorized(request, 'opml_read')


def opml_write_permission(request: Request):
    _authorized(request, 'opml_write')


def feed_delete_permission(request: Request):
    _authorized(request, 'feed_delete')


def feed_refresh_permission(request: Request):
    _authorized(request, 'feed_refresh')


def feed_rules_write_permission(request: Request):
    _authorized(request, 'feed_rules_write')


def feeds_write_permission(request: Request):
    _authorized(request, 'feeds_write')


def playlist_write_permission(request: Request):
    _authorized(request, 'playlist_write')


def playlist_rules_write_permission(request: Request):
    _authorized(request, 'playlist_rules_write')


def audio_permission(request: Request):
    _authorized(request, 'audio')


def playback_permission(request: Request):
    _authorized(request, 'playback')


def obs_status_permission(request: Request):
    _authorized(request, 'obs_status')


def obs_direct_status_permission(request: Request):
    _authorized(request, 'obs_direct_status')


def obs_output_read_permission(request: Request):
    _authorized(request, 'obs_output_read')


def obs_vst_read_permission(request: Request):
    _authorized(request, 'obs_vst_read')


def obs_vst_write_permission(request: Request):
    _authorized(request, 'obs_vst_write')


def obs_vst_dialog_permission(request: Request):
    _authorized(request, 'obs_vst_dialog')


def obs_scene_create_read_permission(request: Request):
    _authorized(request, 'obs_scene_create_read')


def obs_scene_create_write_permission(request: Request):
    _authorized(request, 'obs_scene_create_write')


def hls_status_permission(request: Request):
    _authorized(request, 'hls_status')


def visual_bridge_status_permission(request: Request):
    _authorized(request, 'visual_bridge_status')


def local_m3u_permission(request: Request):
    _authorized(request, 'local_m3u')


def local_control_permission(request: Request):
    _authorized(request, 'local_control')


def playback_read_permission(request: Request):
    _authorized(request, 'playback_read')


def news_permission(request: Request):
    _authorized(request, 'news')


def prompts_permission(request: Request):
    _authorized(request, 'prompts')


def prompts_preview_permission(request: Request):
    _authorized(request, 'prompts_preview')


def prompts_write_permission(request: Request):
    _authorized(request, 'prompts_write')


def music_styles_permission(request: Request):
    _authorized(request, 'music_styles')


def music_styles_write_permission(request: Request):
    _authorized(request, 'music_styles_write')


def obs_metrics_permission(request: Request):
    _authorized(request, 'obs_metrics')


def creation_sets_permission(request: Request):
    _authorized(request, 'creation_sets')


def creation_sets_write_permission(request: Request):
    _authorized(request, 'creation_sets_write')


def creation_sets_preview_permission(request: Request):
    _authorized(request, 'creation_sets_preview')

def creation_set_transfer_read_permission(request: Request):
    _authorized(request, 'creation_set_transfer_read')

def creation_set_transfer_write_permission(request: Request):
    _authorized(request, 'creation_set_transfer_write')


def text_generation_read_permission(request: Request):
    _authorized(request, 'text_generation_read')


def text_generation_input_permission(request: Request):
    _authorized(request, 'text_generation_input')


def text_generation_local_permission(request: Request):
    _authorized(request, 'text_generation_local')


def text_generation_cloud_permission(request: Request):
    _authorized(request, 'text_generation_cloud')


def text_generation_plugin_permission(request: Request):
    _authorized(request, 'text_generation_plugin')


def text_generation_plugin_read_permission(request: Request):
    _authorized(request, 'text_generation_plugin_read')


def news_write_permission(request: Request):
    _authorized(request, 'news_write')


def lyrics_permission(request: Request):
    _authorized(request, 'lyrics')


def lyrics_write_permission(request: Request):
    _authorized(request, 'lyrics_write')


def lyrics_review_permission(request: Request):
    _authorized(request, 'lyrics_review')


def lyrics_approve_permission(request: Request):
    _authorized(request, 'lyrics_approve')


def jobs_permission(request: Request):
    _authorized(request, 'jobs')


def jobs_input_permission(request: Request):
    _authorized(request, 'jobs_input')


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


def tracks_review_permission(request: Request):
    _authorized(request, 'tracks_review')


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


def obs_stream_preview_permission(request: Request):
    _authorized(request, 'obs_stream_preview')


def obs_scene_preview_permission(request: Request):
    _authorized(request, 'obs_scene_preview')


def obs_sync_preview_permission(request: Request):
    _authorized(request, 'obs_sync_preview')


def obs_sync_write_permission(request: Request):
    _authorized(request, 'obs_sync_write')


def workflow_permission(request: Request):
    _authorized(request, 'workflow')


def activity_permission(request: Request):
    _authorized(request, 'activity')


def access_history_permission(request: Request):
    _authorized(request, 'access_history')


def session_read_permission(request: Request):
    _authorized(request, 'session_read')


def session_revoke_permission(request: Request):
    _authorized(request, 'session_revoke')


def provider_credential_save_permission(request: Request):
    _authorized(request, 'provider_credential_save')


def provider_credential_delete_permission(request: Request):
    _authorized(request, 'provider_credential_delete')


def vst3_status_permission(request: Request):
    _authorized(request, 'vst3_status')


def vst3_snapshot_read_permission(request: Request):
    _authorized(request, 'vst3_snapshot_read')


def system_metrics_permission(request: Request):
    _authorized(request, 'system_metrics')


def backup_catalog_permission(request: Request):
    _authorized(request, 'backup_catalog')

def orphan_results_read_permission(request: Request):
    _authorized(request, 'orphan_results_read')

def orphan_results_audio_permission(request: Request):
    _authorized(request, 'orphan_results_audio')

def work_link_cleanup_write_permission(request: Request):
    _authorized(request, 'work_link_cleanup_write')


def backup_bytes_permission(request: Request):
    _authorized(request, 'backup_bytes')


def backup_create_permission(request: Request):
    _authorized(request, 'backup_create')

def backup_cleanup_write_permission(request: Request):
    _authorized(request, 'backup_cleanup_write')

def backup_upload_write_permission(request: Request):
    _authorized(request, 'backup_upload_write')


def backup_verify_permission(request: Request):
    _authorized(request, 'backup_verify')


def backup_restore_permission(request: Request):
    _authorized(request, 'backup_restore')


def dataset_selection_read_permission(request: Request):
    _authorized(request, 'dataset_selection_read')


def dataset_selection_write_permission(request: Request):
    _authorized(request, 'dataset_selection_write')


def plugin_registry_read_permission(request: Request):
    _authorized(request, 'plugin_registry_read')


def plugin_inspect_permission(request: Request):
    _authorized(request, 'plugin_inspect')


def plugin_registry_write_permission(request: Request):
    _authorized(request, 'plugin_registry_write')


def models_license_request_permission(request: Request):
    _authorized(request, 'models_license_request')


def models_license_read_permission(request: Request):
    _authorized(request, 'models_read')


def model_transfer_read_permission(request: Request):
    _authorized(request, 'model_transfer_read')


def model_download_permission(request: Request):
    _authorized(request, 'model_download')


def model_import_permission(request: Request):
    _authorized(request, 'model_import')


def model_transfer_cancel_permission(request: Request):
    _authorized(request, 'model_transfer_cancel')


def provider_status_permission(request: Request):
    _authorized(request, 'provider_status')


def alerts_read_permission(request: Request):
    _authorized(request, 'alerts_read')


def alerts_write_permission(request: Request):
    _authorized(request, 'alerts_write')


def obs_monitor_write_permission(request: Request):
    _authorized(request, 'obs_monitor_write')


def _scene_control_scope(action: str) -> str:
    return {'scene':'obs_scene_switch', 'audio_on':'obs_scene_audio', 'audio_off':'obs_scene_audio',
            'resize_visual':'obs_scene_visual', 'fit_visual':'obs_scene_visual'}[action]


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


class RecoverablePromptRevision(RevisionCreate):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_revision_id: str = Field(min_length=36, max_length=36)

    @field_validator('request_revision_id', 'expected_revision_id')
    @classmethod
    def canonical_revision(cls, value):
        return music_styles.canonical_id(value)


class AgentUpdateDraft(stream_profiles.UpdateDraft):
    model_config = ConfigDict(json_schema_extra={'required': [*stream_profiles.Draft.model_fields, 'expected_revision']})

    @model_validator(mode='before')
    @classmethod
    def require_complete_draft(cls, value):
        if not isinstance(value, dict) or not set(stream_profiles.Draft.model_fields).issubset(value):
            raise ValueError('Pro změnu je nutný celý aktuální návrh.')
        return value


class AgentMusicStyleUpdate(music_styles.StyleUpdate):
    model_config = ConfigDict(json_schema_extra={'required': ['name', 'description', 'instruction', 'enabled', 'expected_revision_id']})
    request_revision_id: str | None = Field(default=None, min_length=36, max_length=36)

    @field_validator('request_revision_id')
    @classmethod
    def validate_request_revision(cls, value):
        return music_styles.canonical_id(value) if value is not None else None

    @model_validator(mode='before')
    @classmethod
    def require_complete_style(cls, value):
        if not isinstance(value, dict) or not {'name', 'description', 'instruction', 'enabled', 'expected_revision_id'} <= set(value):
            raise ValueError('Pro změnu je nutný celý styl a očekávaná verze.')
        return value


class AgentMusicStyleChange(BaseModel):
    id: str
    style_id: str
    sequence: int


class AgentSetUpdate(creation_sets.SetUpdate):
    model_config = ConfigDict(json_schema_extra={'required': [*creation_sets.SetContent.model_fields, 'expected_revision_id']})
    request_revision_id: str | None = Field(default=None, min_length=36, max_length=36)

    @field_validator('request_revision_id')
    @classmethod
    def validate_request_revision(cls, value):
        return music_styles.canonical_id(value) if value is not None else None

    @model_validator(mode='before')
    @classmethod
    def require_complete_set(cls, value):
        if not isinstance(value, dict) or not set(creation_sets.SetContent.model_fields).union({'expected_revision_id'}).issubset(value):
            raise ValueError('Pro změnu je nutná úplná sada a očekávaná verze.')
        return value


class AgentSetChange(BaseModel):
    id: str
    set_id: str
    sequence: int


def set_change(result: creation_sets.SetView) -> AgentSetChange:
    return AgentSetChange(id=result.id, set_id=result.set_id, sequence=result.sequence)


def style_change(result: music_styles.StyleRevisionView) -> AgentMusicStyleChange:
    return AgentMusicStyleChange(id=result.id, style_id=result.style_id, sequence=result.sequence)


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


@app.get('/api/v1/prompts/{prompt_id}/revisions/{revision_id}', response_model=AgentPromptRevision,
         dependencies=[Depends(prompts_permission)])
def read_prompt_revision(prompt_id: str, revision_id: str, response: Response, session: Session = Depends(session_for_request)):
    prompt_id = _canonical_id(prompt_id); revision_id = _canonical_id(revision_id)
    row = session.get(PromptRevision, revision_id)
    if row is None or row.template_id != prompt_id:
        raise HTTPException(404, 'Verze promptu nebyla nalezena.')
    response.headers['Cache-Control'] = 'private, no-store'
    return AgentPromptRevision(**RevisionView.model_validate(row).model_dump(), prompt_id=prompt_id)


@app.get('/api/v1/prompt-edit-receipts/{request_id}',response_model=agent_library_edit.Receipt,dependencies=[Depends(prompts_permission)])
def read_prompt_edit_receipt(request_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_library_edit.get('prompt',_canonical_id(request_id),session)

@app.post('/api/v1/prompts/{prompt_id}/recoverable-edits',response_model=agent_library_edit.Receipt,dependencies=[Depends(prompts_write_permission)])
def edit_prompt_recoverable(prompt_id:str,data:agent_library_edit.PromptEdit,session:Session=Depends(session_for_request)):
    return agent_library_edit.edit('prompt',_canonical_id(prompt_id),data,session)

@app.post('/api/v1/prompts/{prompt_id}/recoverable-revisions', response_model=AgentPromptRevision,
          dependencies=[Depends(prompts_write_permission)])
def recoverable_prompt_revision(prompt_id: str, data: RecoverablePromptRevision, session: Session = Depends(session_for_request)):
    prompt_id = _canonical_id(prompt_id)
    session.execute(text('BEGIN IMMEDIATE'))
    row = session.get(PromptRevision, data.request_revision_id)
    if row is not None:
        predecessor = session.scalar(select(PromptRevision).where(PromptRevision.template_id == prompt_id,
                                                                   PromptRevision.sequence == row.sequence - 1))
        if (row.template_id != prompt_id or predecessor is None or predecessor.id != data.expected_revision_id
                or row.instruction != data.instruction or row.origin != 'local'):
            raise HTTPException(409, 'Identifikátor verze již patří jinému zadání.')
    else:
        get_template(session, prompt_id)
        current = session.scalar(select(PromptRevision).where(PromptRevision.template_id == prompt_id)
                                 .order_by(PromptRevision.sequence.desc()).limit(1))
        if current is None or current.id != data.expected_revision_id:
            raise HTTPException(409, 'Prompt se mezitím změnil. Načtěte jej znovu.')
        row = PromptRevision(id=data.request_revision_id, template_id=prompt_id, sequence=current.sequence + 1,
                             instruction=data.instruction, origin='local')
        session.add(row); session.flush()
    result = AgentPromptRevision(**RevisionView.model_validate(row).model_dump(), prompt_id=prompt_id)
    session.commit(); return result


@app.post('/api/v1/prompts/{prompt_id}', response_model=PromptView, status_code=201,
          dependencies=[Depends(prompts_write_permission)])
def create_agent_prompt(prompt_id: str, data: PromptCreate, session: Session = Depends(session_for_request)):
    prompt_id = _canonical_id(prompt_id)
    session.execute(text('BEGIN IMMEDIATE'))
    if session.get(PromptTemplate, prompt_id) is not None:
        raise HTTPException(409, 'Identifikátor již existuje. Ověřte uložený prompt před dalším pokusem.')
    template = PromptTemplate(id=prompt_id, name=data.name, enabled=True)
    session.add(template)
    session.flush()
    session.add(PromptRevision(template_id=prompt_id, sequence=1, instruction=data.instruction))
    session.commit()
    return prompt_view(session, template)


@app.post('/api/v1/prompt-creations/{prompt_id}', response_model=agent_prompt_creation.Receipt, dependencies=[Depends(prompts_write_permission)])
def create_agent_prompt_recoverably(prompt_id:str,data:PromptCreate,session:Session=Depends(session_for_request)):
    return agent_prompt_creation.create(_canonical_id(prompt_id),data,session)


@app.get('/api/v1/prompt-creations/{prompt_id}', response_model=agent_prompt_creation.Receipt, dependencies=[Depends(prompts_permission)])
def read_agent_prompt_creation(prompt_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_prompt_creation.lookup(_canonical_id(prompt_id),session)


@app.post('/api/v1/prompts/{prompt_id}/revisions', response_model=PromptView,
          dependencies=[Depends(prompts_write_permission)])
def revise_agent_prompt(prompt_id: str, data: RevisionCreate, session: Session = Depends(session_for_request)):
    _canonical_id(data.expected_revision_id)
    return revise_prompt(_canonical_id(prompt_id), data, session)


@app.post('/api/v1/prompts/{prompt_id}/preview', response_model=PreviewView, dependencies=[Depends(prompts_preview_permission)])
def agent_preview_prompt(prompt_id: str, data: PreviewInput, session: Session = Depends(session_for_request)):
    _canonical_id(data.article_id)
    return preview_prompt(_canonical_id(prompt_id), data, session)


@app.get('/api/v1/prompt-metadata/requests/{request_id}', response_model=agent_prompt_metadata.Receipt, dependencies=[Depends(prompts_permission)])
def agent_prompt_metadata_request(request_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_prompt_metadata.lookup(_canonical_id(request_id), session)


@app.get('/api/v1/prompts/{prompt_id}/metadata-context', response_model=agent_prompt_metadata.MetadataContext, dependencies=[Depends(prompts_permission)])
def agent_prompt_metadata_context(prompt_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_prompt_metadata.context(_canonical_id(prompt_id), session)


@app.post('/api/v1/prompts/{prompt_id}/metadata', response_model=agent_prompt_metadata.Receipt, dependencies=[Depends(prompts_write_permission)])
def update_agent_prompt_metadata(prompt_id: str, data: agent_prompt_metadata.MetadataInput, session: Session = Depends(session_for_request)):
    return agent_prompt_metadata.update(_canonical_id(prompt_id), data, session)


@app.get('/api/v1/music/styles', response_model=list[music_styles.StyleRevisionView], dependencies=[Depends(music_styles_permission)])
def read_music_styles(response: Response, limit: int = Query(default=10, ge=1, le=25),
                      offset: int = Query(default=0, ge=0, le=100000), q: str = Query(default='', max_length=160),
                      enabled: bool | None = None, session: Session = Depends(session_for_request)):
    return music_styles.list_styles(response, limit=limit, offset=offset, q=q, enabled=enabled, session=session)


@app.get('/api/v1/music/styles/revisions/{revision_id}', response_model=music_styles.StyleRevisionView, dependencies=[Depends(music_styles_permission)])
def read_music_style_revision(revision_id: str, response: Response, session: Session = Depends(session_for_request)):
    return music_styles.get_revision(_canonical_id(revision_id), response, session)

@app.get('/api/v1/music/style-edit-receipts/{request_id}', response_model=agent_library_edit.Receipt, dependencies=[Depends(music_styles_permission)])
def read_style_edit_receipt(request_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_library_edit.get('style',_canonical_id(request_id),session)

@app.post('/api/v1/music/styles/{style_id}/recoverable-edits', response_model=agent_library_edit.Receipt, dependencies=[Depends(music_styles_write_permission)])
def edit_style_recoverable(style_id:str,data:agent_library_edit.StyleEdit,session:Session=Depends(session_for_request)):
    return agent_library_edit.edit('style',_canonical_id(style_id),data,session)


@app.get('/api/v1/music/styles/{style_id}', response_model=music_styles.StyleRevisionView, dependencies=[Depends(music_styles_permission)])
def read_music_style(style_id: str, response: Response, session: Session = Depends(session_for_request)):
    return music_styles.get_style(_canonical_id(style_id), response, session)


@app.get('/api/v1/music/styles/{style_id}/revisions', response_model=list[music_styles.StyleRevisionView], dependencies=[Depends(music_styles_permission)])
def read_music_style_revisions(style_id: str, response: Response, limit: int = Query(default=10, ge=1, le=25),
                               offset: int = Query(default=0, ge=0, le=100000), session: Session = Depends(session_for_request)):
    return music_styles.list_revisions(_canonical_id(style_id), response, limit=limit, offset=offset, session=session)


@app.post('/api/v1/music/styles', response_model=AgentMusicStyleChange, status_code=201, dependencies=[Depends(music_styles_write_permission)])
def create_agent_music_style(data: music_styles.StyleCreate, session: Session = Depends(session_for_request)):
    return style_change(music_styles.create_style(data, session))


@app.post('/api/v1/music/style-creations', response_model=agent_library_creation.Receipt, dependencies=[Depends(music_styles_write_permission)])
def create_recoverable_music_style(data: music_styles.StyleCreate, session: Session = Depends(session_for_request)):
    return agent_library_creation.create('style', 'create', data, None, session)


@app.post('/api/v1/music/styles/{style_id}/creation-requests', response_model=agent_library_creation.Receipt, dependencies=[Depends(music_styles_write_permission)])
def duplicate_recoverable_music_style(style_id: str, data: music_styles.StyleDuplicate, session: Session = Depends(session_for_request)):
    return agent_library_creation.create('style', 'duplicate', data, _canonical_id(style_id), session)


@app.get('/api/v1/music/style-creations/{identifier}', response_model=agent_library_creation.Receipt, dependencies=[Depends(music_styles_permission)])
def read_music_style_creation(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_library_creation.lookup('style', identifier, session)


@app.put('/api/v1/music/styles/{style_id}', response_model=AgentMusicStyleChange, dependencies=[Depends(music_styles_write_permission)])
def update_agent_music_style(style_id: str, data: AgentMusicStyleUpdate, session: Session = Depends(session_for_request)):
    identifier = _canonical_id(style_id)
    if data.request_revision_id is None:
        legacy = music_styles.StyleUpdate.model_validate(data.model_dump(exclude={'request_revision_id'}))
        return style_change(music_styles.update_style(identifier, legacy, session))
    return style_change(music_styles.update_style_with_revision_id(identifier, data, session))


@app.post('/api/v1/music/styles/{style_id}/duplicate', response_model=AgentMusicStyleChange, status_code=201, dependencies=[Depends(music_styles_write_permission)])
def duplicate_agent_music_style(style_id: str, data: music_styles.StyleDuplicate, session: Session = Depends(session_for_request)):
    return style_change(music_styles.duplicate_style(_canonical_id(style_id), data, session))


@app.get('/api/v1/obs-metrics', dependencies=[Depends(obs_metrics_permission)])
def read_obs_metrics(response: Response, minutes: int = Query(default=60, ge=1, le=10080),
                     bucket_seconds: int = Query(default=60, ge=10, le=3600), session: Session = Depends(session_for_request)):
    result = obs_metrics.history(response, minutes, bucket_seconds, session)
    return result


@app.get('/api/v1/creation-sets', response_model=list[creation_sets.SetView], dependencies=[Depends(creation_sets_permission)])
def read_creation_sets(response: Response, limit: int = Query(default=10, ge=1, le=25), offset: int = Query(default=0, ge=0, le=100000),
                       q: str = Query(default='', max_length=160), enabled: bool | None = None, session: Session = Depends(session_for_request)):
    return creation_sets.list_sets(response, limit=limit, offset=offset, q=q, enabled=enabled, session=session)


@app.get('/api/v1/creation-set-edit-receipts/{request_id}',response_model=agent_library_edit.Receipt,dependencies=[Depends(creation_sets_permission)])
def read_set_edit_receipt(request_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_library_edit.get('set',_canonical_id(request_id),session)

@app.post('/api/v1/creation-sets/{set_id}/recoverable-edits',response_model=agent_library_edit.Receipt,dependencies=[Depends(creation_sets_write_permission)])
def edit_set_recoverable(set_id:str,data:agent_library_edit.SetEdit,session:Session=Depends(session_for_request)):
    return agent_library_edit.edit('set',_canonical_id(set_id),data,session)

@app.get('/api/v1/creation-sets/revisions/{revision_id}', response_model=creation_sets.SetView, dependencies=[Depends(creation_sets_permission)])
def read_creation_set_revision(revision_id: str, response: Response, session: Session = Depends(session_for_request)):
    return creation_sets.get_revision(_canonical_id(revision_id), response, session)


@app.get('/api/v1/creation-sets/{set_id}', response_model=creation_sets.SetView, dependencies=[Depends(creation_sets_permission)])
def read_creation_set(set_id: str, response: Response, session: Session = Depends(session_for_request)):
    return creation_sets.get_set(_canonical_id(set_id), response, session)


@app.get('/api/v1/creation-sets/{set_id}/revisions', response_model=list[creation_sets.SetView], dependencies=[Depends(creation_sets_permission)])
def read_creation_set_revisions(set_id: str, response: Response, limit: int = Query(default=10, ge=1, le=25), offset: int = Query(default=0, ge=0, le=100000), session: Session = Depends(session_for_request)):
    return creation_sets.list_revisions(_canonical_id(set_id), response, limit=limit, offset=offset, session=session)


@app.post('/api/v1/creation-sets', response_model=AgentSetChange, status_code=201, dependencies=[Depends(creation_sets_write_permission)])
def create_agent_set(data: creation_sets.SetCreate, session: Session = Depends(session_for_request)):
    return set_change(creation_sets.create_set(data, session))


@app.post('/api/v1/creation-set-creations', response_model=agent_library_creation.Receipt, dependencies=[Depends(creation_sets_write_permission)])
def create_recoverable_set(data: creation_sets.SetCreate, session: Session = Depends(session_for_request)):
    return agent_library_creation.create('set', 'create', data, None, session)


@app.post('/api/v1/creation-sets/{set_id}/creation-requests', response_model=agent_library_creation.Receipt, dependencies=[Depends(creation_sets_write_permission)])
def duplicate_recoverable_set(set_id: str, data: creation_sets.SetDuplicate, session: Session = Depends(session_for_request)):
    return agent_library_creation.create('set', 'duplicate', data, _canonical_id(set_id), session)


@app.get('/api/v1/creation-set-creations/{identifier}', response_model=agent_library_creation.Receipt, dependencies=[Depends(creation_sets_permission)])
def read_creation_set_creation(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_library_creation.lookup('set', identifier, session)


@app.put('/api/v1/creation-sets/{set_id}', response_model=AgentSetChange, dependencies=[Depends(creation_sets_write_permission)])
def update_agent_set(set_id: str, data: AgentSetUpdate, session: Session = Depends(session_for_request)):
    identifier = _canonical_id(set_id)
    if data.request_revision_id is None:
        legacy = creation_sets.SetUpdate.model_validate(data.model_dump(exclude={'request_revision_id'}))
        return set_change(creation_sets.update_set(identifier, legacy, session))
    return set_change(creation_sets.update_set_with_revision_id(identifier, data, session))


@app.post('/api/v1/creation-sets/{set_id}/duplicate', response_model=AgentSetChange, status_code=201, dependencies=[Depends(creation_sets_write_permission)])
def duplicate_agent_set(set_id: str, data: creation_sets.SetDuplicate, session: Session = Depends(session_for_request)):
    return set_change(creation_sets.duplicate_set(_canonical_id(set_id), data, session))


@app.post('/api/v1/creation-sets/{set_id}/prepare', response_model=creation_sets.PreparedSet, dependencies=[Depends(creation_sets_preview_permission)])
def prepare_agent_set(set_id: str, data: creation_sets.SetPrepare, response: Response, session: Session = Depends(session_for_request)):
    return creation_sets.prepare_set(_canonical_id(set_id), data, response, session)


@app.get('/api/v1/creation-sets/{set_id}/revisions/{revision_id}/export', response_model=creation_set_export.Export, dependencies=[Depends(creation_sets_preview_permission)])
def export_agent_set_revision(set_id: str, revision_id: str, session: Session = Depends(session_for_request)):
    return creation_set_export.make_export(_canonical_id(set_id),_canonical_id(revision_id),session)

@app.post('/api/v1/creation-set-transfer/preview',response_model=creation_set_export.Export,dependencies=[Depends(creation_set_transfer_read_permission)])
async def preview_agent_set_import(request:Request,response:Response):
    data=await creation_set_export.parse_import_body(request,creation_set_export.ImportPreview)
    response.headers['Cache-Control']='private, no-store'
    return creation_set_export.validate_archive(data.archive)

@app.post('/api/v1/creation-set-transfer/import',response_model=creation_set_import.ImportReceipt,dependencies=[Depends(creation_set_transfer_write_permission)])
async def import_agent_set(request:Request,response:Response,session:Session=Depends(session_for_request)):
    data=await creation_set_export.parse_import_body(request,creation_set_import.ImportRequest)
    response.headers['Cache-Control']='private, no-store'
    return creation_set_import.import_archive(data,session)

@app.get('/api/v1/creation-set-transfer/imports/{request_id}',response_model=creation_set_import.ImportReceipt,dependencies=[Depends(creation_set_transfer_read_permission)])
def get_agent_set_import(request_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return creation_set_import.lookup(_canonical_id(request_id),session)

@app.get('/api/v1/creation-set-transfer/revisions/{revision_id}/origin',response_model=creation_set_import.ImportOrigin,dependencies=[Depends(creation_set_transfer_read_permission)])
def get_agent_set_import_origin(revision_id:str,response:Response,session:Session=Depends(session_for_request)):
    return creation_set_import.get_import_origin(_canonical_id(revision_id),response,session)


@app.get('/api/v1/text-generations', response_model=list[lyric_generation.GenerationHistoryItem], dependencies=[Depends(text_generation_read_permission)])
def read_text_generations(response: Response, limit: int = Query(default=10, ge=1, le=25),
                          offset: int = Query(default=0, ge=0, le=1000000), session: Session = Depends(session_for_request)):
    return lyric_generation.generation_history(response, limit=limit, offset=offset, session=session)


@app.get('/api/v1/text-generations/by-request/{request_key}', response_model=lyric_generation.GenerationStatus, dependencies=[Depends(text_generation_read_permission)])
def read_text_generation_by_request(request_key: str, session: Session = Depends(session_for_request)):
    return lyric_generation.get_generation_by_request(_canonical_id(request_key), session)


@app.get('/api/v1/text-generations/{generation_id}/input', response_model=lyric_generation.GenerationRequestInputView, dependencies=[Depends(text_generation_input_permission)])
def read_text_generation_input(generation_id: str, response: Response, session: Session = Depends(session_for_request)):
    return lyric_generation.generation_input(_canonical_id(generation_id), response, session)


@app.get('/api/v1/text-generations/{generation_id}', response_model=lyric_generation.GenerationStatus, dependencies=[Depends(text_generation_read_permission)])
def read_text_generation(generation_id: str, session: Session = Depends(session_for_request)):
    return lyric_generation.get_generation(_canonical_id(generation_id), session)


@app.get('/api/v1/text-generation-plugins', dependencies=[Depends(text_generation_plugin_read_permission)])
def read_text_generation_plugins(response: Response):
    return lyric_generation.list_plugins(response)


@app.post('/api/v1/text-generations/local', response_model=lyric_generation.GenerationStatus, dependencies=[Depends(text_generation_local_permission)])
async def create_local_text_generation(data: lyric_generation.LocalGenerationInput, session: Session = Depends(session_for_request)):
    return await lyric_generation.generate_local(data, session)


@app.post('/api/v1/text-generations/cloud', response_model=lyric_generation.GenerationStatus, dependencies=[Depends(text_generation_cloud_permission)])
async def create_cloud_text_generation(data: lyric_generation.CloudGenerationInput, session: Session = Depends(session_for_request)):
    return await lyric_generation.generate_cloud(data, session)


@app.post('/api/v1/text-generations/plugin', response_model=lyric_generation.GenerationStatus, dependencies=[Depends(text_generation_plugin_permission)])
async def create_plugin_text_generation(data: lyric_generation.PluginGenerationInput, session: Session = Depends(session_for_request)):
    return await lyric_generation.generate_plugin(data, session)


@app.get('/api/v1/feeds', response_model=list[FeedView], dependencies=[Depends(news_permission)])
def read_feeds(limit: int = Query(default=25, ge=1, le=50), offset: int = Query(default=0, ge=0, le=1000000), attention_only: bool = False,
               session: Session = Depends(session_for_request)):
    from newsrs.feeds import needs_attention
    query = select(Feed).order_by(Feed.created_at, Feed.id)
    if attention_only: query = query.where(needs_attention())
    return list(session.scalars(query.offset(offset).limit(limit)))


@app.post('/api/v1/prompt-transfer/preview', response_model=agent_prompt_transfer.Preview, dependencies=[Depends(prompt_transfer_read_permission)])
async def preview_agent_prompt_transfer(request: Request):
    data = await agent_prompt_transfer.parse_request(request, agent_prompt_transfer.TransferInput)
    return agent_prompt_transfer.preview(data)


@app.post('/api/v1/prompt-transfer/import', response_model=agent_prompt_transfer.Receipt, dependencies=[Depends(prompt_transfer_write_permission)])
async def import_agent_prompt_transfer(request: Request, session: Session = Depends(session_for_request)):
    data = await agent_prompt_transfer.parse_request(request, agent_prompt_transfer.ImportInput)
    return agent_prompt_transfer.import_prompts(data, session)


@app.get('/api/v1/feed-refresh-policy', dependencies=[Depends(news_permission)])
def read_agent_feed_refresh_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_feed_refresh.policy(session)


@app.get('/api/v1/feed-refresh-requests/{identifier}', response_model=agent_feed_refresh.Review, dependencies=[Depends(news_permission)])
def read_agent_feed_refresh_request(identifier: str, session: Session = Depends(session_for_request)):
    return agent_feed_refresh.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/feeds/{feed_id}/refresh-requests', response_model=agent_feed_refresh.Review, dependencies=[Depends(feed_refresh_permission)])
def create_agent_feed_refresh_request(feed_id: str, data: agent_feed_refresh.Proposal, session: Session = Depends(session_for_request)):
    return agent_feed_refresh.submit(_canonical_id(feed_id), data, session)


@app.post('/api/v1/feed-refresh-requests/{identifier}/execute', response_model=agent_feed_refresh.Review, dependencies=[Depends(feed_refresh_permission)])
def execute_agent_feed_refresh(identifier: str, session: Session = Depends(session_for_request)):
    identifier=_canonical_id(identifier)
    result,claimed=agent_feed_refresh.claim(identifier,session)
    return agent_feed_refresh.execute(identifier,session) if claimed else result


@app.get('/api/v1/prompt-transfer/imports/{identifier}', response_model=agent_prompt_transfer.Receipt, dependencies=[Depends(prompt_transfer_read_permission)])
def read_agent_prompt_import(identifier: str, session: Session = Depends(session_for_request)):
    return agent_prompt_transfer.lookup(_canonical_id(identifier), session)


@app.get('/api/v1/prompt-transfer/export', response_model=agent_prompt_transfer.ExportChunk, dependencies=[Depends(prompt_transfer_read_permission)])
def export_agent_prompt_transfer(format: Literal['json','zip']='json', offset: int=Query(default=0,ge=0,le=agent_prompt_transfer.MAX_EXPORT),
                                 sha256: str | None=Query(default=None,pattern=r'^[0-9a-f]{64}$'), session: Session = Depends(session_for_request)):
    return agent_prompt_transfer.export(format,offset,sha256,session)


@app.get('/api/v1/feed-rule-policy', dependencies=[Depends(news_permission)])
def read_agent_feed_rule_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'; return agent_feed_rule.policy(session)


@app.get('/api/v1/feed-rule-requests/{identifier}', response_model=agent_feed_rule.Review, dependencies=[Depends(news_permission)])
def read_agent_feed_rule_request(identifier: str, session: Session = Depends(session_for_request)):
    return agent_feed_rule.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/feeds/{feed_id}/rule-requests', response_model=agent_feed_rule.Review, dependencies=[Depends(feed_rules_write_permission)])
def create_agent_feed_rule_request(feed_id: str, data: agent_feed_rule.Proposal, session: Session = Depends(session_for_request)):
    return agent_feed_rule.submit(_canonical_id(feed_id), data, session)


@app.get('/api/v1/feed-update-policy', dependencies=[Depends(news_permission)])
def read_feed_update_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'; return agent_feed_update.policy(session)


@app.get('/api/v1/feed-update-requests/{identifier}', response_model=agent_feed_update.Review, dependencies=[Depends(news_permission)])
def read_feed_update_request(identifier: str, session: Session = Depends(session_for_request)):
    return agent_feed_update.lookup(_canonical_id(identifier), session)


@app.get('/api/v1/feeds/{feed_id}/configuration', response_model=agent_feed_update.Context, dependencies=[Depends(news_permission)])
def read_feed_configuration(feed_id: str, session: Session = Depends(session_for_request)):
    return agent_feed_update.context(_canonical_id(feed_id), session)


@app.post('/api/v1/feeds/{feed_id}/update-requests', response_model=agent_feed_update.Review, dependencies=[Depends(feeds_write_permission)])
def request_feed_update(feed_id: str, data: agent_feed_update.Proposal, session: Session = Depends(session_for_request)):
    return agent_feed_update.submit(_canonical_id(feed_id), data, session)


@app.get('/api/v1/feed-creations/{identifier}', response_model=agent_feed_create.Receipt, dependencies=[Depends(news_permission)])
def get_agent_feed_creation(identifier: str, session: Session = Depends(session_for_request)):
    return agent_feed_create.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/feed-creations', response_model=agent_feed_create.Receipt, dependencies=[Depends(feeds_write_permission)])
def create_agent_feed(data: agent_feed_create.Create, session: Session = Depends(session_for_request)):
    return agent_feed_create.create(data, session)


@app.get('/api/v1/feeds/{feed_id}/selection-rule', response_model=selection_rules.SelectionRuleView, dependencies=[Depends(news_permission)])
def read_feed_selection_rule(feed_id: str, response: Response, session: Session = Depends(session_for_request)):
    return selection_rules.get_rule(_canonical_id(feed_id), response, session)


@app.get('/api/v1/feeds/{feed_id}/conflicts', response_model=agent_feed_context.ConflictPage, response_model_exclude_unset=True, dependencies=[Depends(news_permission)])
def read_feed_conflicts(feed_id: str, response: Response, state: Literal['pending', 'skipped', 'assigned'] = 'pending',
                        offset: int = Query(default=0, ge=0, le=1000000), session: Session = Depends(session_for_request)):
    return feed_conflicts.list_conflicts(_canonical_id(feed_id), response, state, offset, session)


@app.get('/api/v1/feeds/{feed_id}/conflicts/{conflict_id}/candidates/{article_id}', response_model=agent_feed_context.CandidateComparison, dependencies=[Depends(news_permission)])
def read_feed_conflict_candidate(feed_id: str, conflict_id: str, article_id: str, response: Response,
                                 session: Session = Depends(session_for_request)):
    return feed_conflicts.conflict_candidate(_canonical_id(feed_id), _canonical_id(conflict_id), _canonical_id(article_id), response, session)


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

@app.get('/api/v1/articles/{article_id}/revisions', response_model=agent_article_history.RevisionPage, dependencies=[Depends(news_permission)])
def agent_article_revisions(article_id: str, response: Response, after: int=Query(default=0,ge=0,le=2**31-1),
                            limit: int=Query(default=10,ge=1,le=25), session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_article_history.revisions(_canonical_id(article_id),after,limit,session)

@app.get('/api/v1/articles/{article_id}/revisions/{revision_id}', response_model=agent_article_history.RevisionDetail, dependencies=[Depends(news_permission)])
def agent_article_revision(article_id: str, revision_id: str, response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_article_history.revision(_canonical_id(article_id),_canonical_id(revision_id),session)

@app.get('/api/v1/articles/{article_id}/decisions', response_model=agent_article_history.DecisionPage, dependencies=[Depends(news_permission)])
def agent_article_decisions(article_id: str, response: Response, after: int=Query(default=0,ge=0,le=2**31-1),
                            limit: int=Query(default=10,ge=1,le=25), session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_article_history.decisions(_canonical_id(article_id),after,limit,session)


@app.post('/api/v1/articles/{article_id}/decision', response_model=AgentDecisionResult, dependencies=[Depends(news_write_permission)])
def decide_article(article_id: str, data: AgentDecisionInput, session: Session = Depends(session_for_request)):
    return agent_decide(_canonical_id(article_id), data, session)


@app.get('/api/v1/article-reviews/policy', dependencies=[Depends(news_permission)])
def read_article_review_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_article_review.policy(session)


@app.get('/api/v1/article-reviews/{identifier}', response_model=agent_article_review.Review, dependencies=[Depends(news_permission)])
def read_article_review(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_article_review.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/articles/{article_id}/review', response_model=agent_article_review.Review, dependencies=[Depends(news_write_permission)])
def propose_article_review(article_id: str, data: agent_article_review.Proposal, session: Session = Depends(session_for_request)):
    return agent_article_review.propose(_canonical_id(article_id), data, session)


@app.post('/api/v1/article-reviews/batch', response_model=list[agent_article_review.Review], dependencies=[Depends(news_write_permission)])
def propose_article_review_batch(data: agent_article_review.BatchProposal, session: Session = Depends(session_for_request)):
    return agent_article_review.propose_batch(data, session)


@app.post('/api/v1/article-review-lookups', response_model=list[agent_article_review.LookupResult], dependencies=[Depends(news_permission)])
def lookup_article_reviews(data: agent_article_review.BatchLookup, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_article_review.lookup_batch(data, session)


@app.get('/api/v1/lyric-reviews/policy', dependencies=[Depends(lyrics_review_permission)])
def read_lyric_review_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_lyric_review.policy(session)


@app.get('/api/v1/lyric-reviews/{identifier}', response_model=agent_lyric_review.Review, dependencies=[Depends(lyrics_review_permission)])
def read_lyric_review(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_lyric_review.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/lyrics/{document_id}/review', response_model=agent_lyric_review.Review, dependencies=[Depends(lyrics_approve_permission)])
def propose_lyric_review(document_id: str, data: agent_lyric_review.Proposal, session: Session = Depends(session_for_request)):
    return agent_lyric_review.propose(_canonical_id(document_id), data, session)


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


@app.get('/api/v1/lyrics/{document_id}/generation-input', response_model=GenerationInputView, dependencies=[Depends(text_generation_input_permission)])
def read_lyric_generation_input(document_id: str, response: Response, session: Session = Depends(session_for_request)):
    return lyric_generation_input(_canonical_id(document_id), response, session)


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


@app.get('/api/v1/lyric-creation-receipts/{request_key}', response_model=AgentLyricCreationReceipt, dependencies=[Depends(lyrics_permission)])
def read_lyric_creation_receipt(request_key: str, session: Session = Depends(session_for_request)):
    return lyric_creation_receipt(_canonical_id(request_key), session)


@app.post('/api/v1/lyrics/{document_id}/revisions', response_model=AgentLyricUpdate, dependencies=[Depends(lyrics_write_permission)])
def edit_agent_lyric(document_id: str, data: AgentLyricEdit, session: Session = Depends(session_for_request)):
    return agent_lyric_edit(_canonical_id(document_id), data, session)


@app.post('/api/v1/lyrics/{document_id}/recoverable-edits', response_model=LyricEditReceipt, dependencies=[Depends(lyrics_write_permission)])
def edit_agent_lyric_recoverably(document_id: str, data: RecoverableLyricEdit, session: Session = Depends(session_for_request)):
    return recoverable_lyric_edit(_canonical_id(document_id), data, session)


@app.get('/api/v1/lyric-edit-receipts/{request_id}', response_model=LyricEditReceipt, dependencies=[Depends(lyrics_permission)])
def read_agent_lyric_edit_receipt(request_id: str, session: Session = Depends(session_for_request)):
    return get_lyric_edit_receipt(_canonical_id(request_id), session)


@app.get('/api/v1/jobs', response_model=list[MusicJobView], dependencies=[Depends(jobs_permission)])
def read_jobs(limit: int = Query(default=10, ge=1, le=25), offset: int = Query(default=0, ge=0, le=1000000),
              status: JobStatus | None = None, lyric_document_id: str | None = Query(default=None, min_length=1, max_length=36),
              attention_only:bool=False,
              session: Session = Depends(session_for_request)):
    return list_jobs(limit=limit, offset=offset, status=status, lyric_document_id=lyric_document_id, attention_only=attention_only, session=session)


@app.post('/api/v1/jobs', response_model=AgentJobCreation, dependencies=[Depends(jobs_write_permission)])
def create_agent_job(data: MusicRequest, session: Session = Depends(session_for_request)):
    return agent_job_create(data, session)


@app.get('/api/v1/jobs/active', response_model=MusicQueueActiveView, dependencies=[Depends(jobs_permission)])
def read_agent_active_jobs(response: Response, session: Session = Depends(session_for_request)):
    return active_jobs(response, session)


@app.get('/api/v1/jobs/next', response_model=MusicQueueNextView, dependencies=[Depends(jobs_permission)])
def read_agent_next_job(response: Response, session: Session = Depends(session_for_request)):
    result = next_job(response, session)
    response.headers['Cache-Control'] = 'private, no-store'
    return result


@app.get('/api/v1/jobs/by-request/{request_key}', response_model=MusicJobRequestLookup, dependencies=[Depends(jobs_permission)])
def read_agent_job_by_request(request_key: str, response: Response, session: Session = Depends(session_for_request)):
    identifier = _canonical_id(request_key)
    response.headers['Cache-Control'] = 'private, no-store'
    return {'request_key': identifier, 'job': get_job_by_request(identifier, session)}


@app.get('/api/v1/jobs/{job_id}', response_model=MusicJobView, dependencies=[Depends(jobs_permission)])
def read_job(job_id: str, session: Session = Depends(session_for_request)):
    _canonical_id(job_id)
    job = session.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(404, 'Úloha nebyla nalezena.')
    return job_view(session, job)


@app.get('/api/v1/jobs/{job_id}/input', response_model=MusicJobInputView, dependencies=[Depends(jobs_input_permission)])
def read_agent_job_input(job_id: str, response: Response, session: Session = Depends(session_for_request)):
    return job_input(_canonical_id(job_id), response, session)


@app.get('/api/v1/jobs/{job_id}/control-context', response_model=AgentJobContext, dependencies=[Depends(jobs_permission)])
def read_agent_job_context(job_id: str, session: Session = Depends(session_for_request)):
    return agent_job_context(_canonical_id(job_id), session)


@app.get('/api/v1/jobs/{job_id}/events/{sequence}', response_model=AgentJobEvent, dependencies=[Depends(jobs_permission)])
def read_agent_job_event(job_id: str, sequence: int = ApiPath(ge=1, lt=2**31), session: Session = Depends(session_for_request)):
    return agent_job_event(_canonical_id(job_id), sequence, session)


@app.post('/api/v1/jobs/{job_id}/cancel', response_model=AgentJobCancellation, dependencies=[Depends(jobs_cancel_permission)])
def cancel_agent_job(job_id: str, data: AgentJobCancel):
    return agent_job_cancel(_canonical_id(job_id), data)


@app.post('/api/v1/job-cancellations/{request_key}', response_model=AgentJobCancellationReceipt, dependencies=[Depends(jobs_cancel_permission)])
def cancel_agent_job_recoverable(request_key: str, data: AgentJobCancelRequest):
    return agent_job_cancel_recoverable(_canonical_id(request_key), _canonical_id(data.job_id),
        AgentJobCancel(expected_status=data.expected_status, expected_sequence=data.expected_sequence))


@app.get('/api/v1/job-cancellations/{request_key}', response_model=AgentJobCancellationReceipt, dependencies=[Depends(jobs_permission)])
def read_agent_job_cancellation(request_key: str, session: Session = Depends(session_for_request)):
    return agent_job_cancellation_receipt(_canonical_id(request_key), session)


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


@app.get('/api/v1/track-reviews/policy', dependencies=[Depends(tracks_review_permission)])
def read_agent_track_review_policy(session: Session = Depends(session_for_request)):
    return agent_review.policy(session)


@app.get('/api/v1/track-reviews/{review_id}', response_model=agent_review.ReviewView, dependencies=[Depends(tracks_review_permission)])
def read_agent_track_review(review_id: str, response: Response, session: Session = Depends(session_for_request)):
    return agent_review.get_request(_canonical_id(review_id), response, session)


@app.post('/api/v1/tracks/{artifact_id}/review', response_model=agent_review.ReviewView, dependencies=[Depends(tracks_write_permission)])
def propose_agent_track_review(artifact_id: str, data: agent_review.TrackProposal, session: Session = Depends(session_for_request)):
    return agent_review.propose(_canonical_id(artifact_id), data, session)


@app.get('/api/v1/tracks/{artifact_id}/audio', operation_id='read_agent_track_audio_api_v1_tracks__artifact_id__audio_get', dependencies=[Depends(track_audio_permission)])
@app.head('/api/v1/tracks/{artifact_id}/audio', operation_id='read_agent_track_audio_api_v1_tracks__artifact_id__audio_head', dependencies=[Depends(track_audio_permission)])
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


@app.get('/api/v1/stream-profiles/{profile_id}/revisions', response_model=agent_stream_history.Page, dependencies=[Depends(stream_settings_permission)])
def agent_stream_profile_revisions(profile_id: str, limit: int=Query(default=10,ge=1,le=25), before: int|None=Query(default=None,ge=1,le=1000001), session: Session=Depends(session_for_request)):
    return agent_stream_history.read_page(session,_canonical_id(profile_id),limit,before)

@app.get('/api/v1/stream-profiles/{profile_id}/revisions/{revision}', response_model=agent_stream_history.Revision, dependencies=[Depends(stream_settings_permission)])
def agent_stream_profile_revision(profile_id: str, revision: int, session: Session=Depends(session_for_request)):
    if not 1<=revision<=agent_stream_history.MAX_REVISION:raise HTTPException(422,'Neplatná verze.')
    return agent_stream_history.read_revision(session,_canonical_id(profile_id),revision)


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


@app.post('/api/v1/stream-profile-creations', response_model=agent_stream_history.Revision, dependencies=[Depends(stream_settings_write_permission)])
def agent_create_stream_profile_recoverably(data: agent_stream_history.RecoverableCreate, session: Session = Depends(session_for_request)):
    return agent_stream_history.create_recoverable(session, data)


@app.post('/api/v1/stream-profiles/{profile_id}/recoverable-edits', response_model=agent_stream_history.EditReceipt, dependencies=[Depends(stream_settings_write_permission)])
def agent_edit_stream_profile_recoverably(profile_id: str, data: agent_stream_history.RecoverableEdit, session: Session = Depends(session_for_request)):
    return agent_stream_history.edit_recoverable(session, _canonical_id(profile_id), data)


@app.get('/api/v1/stream-profile-edit-receipts/{request_id}', response_model=agent_stream_history.EditReceipt, dependencies=[Depends(stream_settings_permission)])
def agent_stream_profile_edit_receipt(request_id: str, session: Session = Depends(session_for_request)):
    return agent_stream_history.edit_receipt(session, _canonical_id(request_id))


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
    session.execute(text('BEGIN IMMEDIATE'))
    if agent_obs_video_review.policy(session)['mode'] != 'direct':
        raise HTTPException(409, 'Uživatelská politika vyžaduje žádost a potvrzení.')
    # Serialize a concurrent policy change until the legacy one-shot action
    # finishes; otherwise switching to review could race the external write.
    result = await agent_obs_video.apply(data, request, response, session)
    session.commit()
    return result


@app.get('/api/v1/obs-video-reviews/policy', dependencies=[Depends(obs_video_preview_permission)])
def agent_obs_video_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_obs_video_review.policy(session)


@app.get('/api/v1/obs-video-reviews/{identifier}', response_model=agent_obs_video_review.Review, dependencies=[Depends(obs_video_preview_permission)])
def agent_obs_video_review_status(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_obs_video_review.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/obs-video-reviews', response_model=agent_obs_video_review.Review, dependencies=[Depends(obs_video_write_permission)])
def agent_obs_video_request(data: agent_obs_video_review.RequestInput, session: Session = Depends(session_for_request)):
    return agent_obs_video_review.create(data, session)


@app.post('/api/v1/obs-video-reviews/execute', response_model=agent_obs_video_review.Review, dependencies=[Depends(obs_video_write_permission)])
async def agent_obs_video_request_execute(data: agent_obs_video_review.RequestInput, request: Request, response: Response, session: Session = Depends(session_for_request)):
    receipt, claimed = agent_obs_video_review.claim(data, session)
    if not claimed: return receipt
    try:
        outcome = await agent_obs_video.apply(agent_obs_video.ApplyRequest(ticket=data.ticket, confirmed=True), request, response, session)
        session.rollback()
        return agent_obs_video_review.finish(data.request_id, outcome['result'], session)
    except BaseException:
        session.rollback()
        agent_obs_video_review.finish(data.request_id, None, session)
        raise


@app.post('/api/v1/obs-stream/preview', dependencies=[Depends(obs_stream_preview_permission)])
async def agent_preview_stream_control(data: agent_stream_control.PreviewInput, request: Request, response: Response):
    return await agent_stream_control.preview(data, request, response)


@app.get('/api/v1/obs-stream/policy', dependencies=[Depends(obs_stream_preview_permission)])
def agent_stream_control_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_stream_control.policy(session)


@app.get('/api/v1/obs-stream/requests/{identifier}', response_model=agent_stream_control.Review, dependencies=[Depends(obs_stream_preview_permission)])
def agent_stream_control_status(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_stream_control.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/obs-stream/requests', response_model=agent_stream_control.Review)
def agent_stream_control_request(data: agent_stream_control.RequestInput, request: Request, session: Session = Depends(session_for_request)):
    _authorized(request, 'obs_stream_' + data.action)
    return agent_stream_control.create(data, session)


@app.post('/api/v1/obs-stream/execute', response_model=agent_stream_control.Review)
async def agent_stream_control_execute(data: agent_stream_control.RequestInput, request: Request, response: Response, session: Session = Depends(session_for_request)):
    _authorized(request, 'obs_stream_' + data.action)
    receipt, claimed = agent_stream_control.claim(data, session)
    if not claimed: return receipt
    try:
        outcome = await agent_stream_control.execute(data, request, response)
        session.rollback()
        return agent_stream_control.finish(data.request_id, outcome, session)
    except BaseException:
        session.rollback()
        agent_stream_control.finish(data.request_id, None, session)
        raise


@app.post('/api/v1/obs-scene-control/preview', response_model=agent_scene_control.PreviewView, dependencies=[Depends(obs_scene_preview_permission)])
async def agent_preview_scene_control(data: agent_scene_control.Intent, request: Request, response: Response, session: Session = Depends(session_for_request)):
    return await agent_scene_control.preview(data, request, response, session)


@app.get('/api/v1/obs-scene-control/policy', dependencies=[Depends(obs_scene_preview_permission)])
def agent_scene_control_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_scene_control.policy(session)


@app.get('/api/v1/obs-scene-control/requests/{identifier}', response_model=agent_scene_control.Review, dependencies=[Depends(obs_scene_preview_permission)])
def agent_scene_control_status(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_scene_control.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/obs-scene-control/requests', response_model=agent_scene_control.Review)
def agent_scene_control_request(data: agent_scene_control.RequestInput, request: Request, session: Session = Depends(session_for_request)):
    _authorized(request, _scene_control_scope(data.action))
    return agent_scene_control.create(data, session)


@app.post('/api/v1/obs-scene-control/execute', response_model=agent_scene_control.Review)
async def agent_scene_control_execute(data: agent_scene_control.RequestInput, request: Request, response: Response, session: Session = Depends(session_for_request)):
    _authorized(request, _scene_control_scope(data.action))
    receipt, claimed = agent_scene_control.claim(data, session)
    if not claimed: return receipt
    try:
        outcome = await agent_scene_control.execute(data, request, response, session)
        session.rollback()
        return agent_scene_control.finish(data.request_id, outcome, session)
    except BaseException:
        session.rollback()
        agent_scene_control.finish(data.request_id, None, session)
        raise


@app.post('/api/v1/obs-sync/preview', response_model=agent_obs_sync.PreviewView, dependencies=[Depends(obs_sync_preview_permission)])
async def agent_preview_obs_sync(data: agent_obs_sync.Intent, request: Request, response: Response, session: Session = Depends(session_for_request)):
    return await agent_obs_sync.preview(data, request, response, session)


@app.get('/api/v1/obs-sync/policy', dependencies=[Depends(obs_sync_preview_permission)])
def agent_obs_sync_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_obs_sync.policy(session)


@app.get('/api/v1/obs-sync/requests/{identifier}', response_model=agent_obs_sync.Review, dependencies=[Depends(obs_sync_preview_permission)])
def agent_obs_sync_status(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_obs_sync.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/obs-sync/requests', response_model=agent_obs_sync.Review, dependencies=[Depends(obs_sync_write_permission)])
def agent_obs_sync_request(data: agent_obs_sync.RequestInput, session: Session = Depends(session_for_request)):
    return agent_obs_sync.create(data, session)


@app.post('/api/v1/obs-sync/execute', response_model=agent_obs_sync.Review, dependencies=[Depends(obs_sync_write_permission)])
async def agent_obs_sync_execute(data: agent_obs_sync.RequestInput, session: Session = Depends(session_for_request)):
    receipt, claimed = agent_obs_sync.claim(data, session)
    if not claimed: return receipt
    try:
        outcome = await agent_obs_sync.execute(data, session)
        session.rollback()
        return agent_obs_sync.finish(data.request_id, outcome, session)
    except BaseException:
        session.rollback()
        agent_obs_sync.finish(data.request_id, None, session)
        raise


@app.get('/api/v1/workflow/status', response_model=agent_statistics.WorkflowSummary, dependencies=[Depends(workflow_permission)])
def agent_workflow_status(response: Response, session: Session = Depends(session_for_request)):
    return workflow_status.workflow_status(response, session)


@app.get('/api/v1/platform-support', response_model=agent_platform_support.PlatformSupport, dependencies=[Depends(workflow_permission)])
def agent_platform_support_report(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_platform_support.platform_support()


@app.get('/api/v1/workflow/articles/{article_id}/lyrics', response_model=agent_statistics.RelatedLyrics, dependencies=[Depends(workflow_permission)])
def agent_workflow_article_lyrics(article_id: str, response: Response, session: Session = Depends(session_for_request)):
    return workflow_status.article_lyrics_status(_canonical_id(article_id), response, session)


@app.get('/api/v1/access-events', response_model=agent_access_history.Page, dependencies=[Depends(access_history_permission)])
def read_agent_access_history(response: Response, before: int | None = Query(default=None, ge=1, le=2**53-1),
                              limit: int = Query(default=25, ge=1, le=25), session: Session = Depends(session_for_request)):
    return access_events.list_access_events(response, before=before, limit=limit, session=session)


@app.get('/api/v1/activity', response_model=agent_statistics.ActivityPage, dependencies=[Depends(activity_permission)])
def agent_activity(response: Response, category: activity.Category = 'all', limit: int = Query(default=25, ge=1, le=25),
                   cursor: str | None = Query(default=None, max_length=512), session: Session = Depends(session_for_request)):
    return activity.activity(response, category=category, limit=limit, cursor=cursor, session=session)


@app.get('/api/v1/system/metrics', response_model=agent_statistics.SystemView, dependencies=[Depends(system_metrics_permission)])
def agent_system_metrics():
    return agent_statistics.system_status()


@app.get('/api/v1/orphan-results', response_model=agent_orphan_results.Page, dependencies=[Depends(orphan_results_read_permission)])
def agent_orphan_results_page(response: Response, offset: int = Query(default=0, ge=0, le=1000000), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_orphan_results.Page.model_validate(orphan_results.list_unregistered(response, offset, session))

@app.get('/api/v1/orphan-results/{job_id}/partials', response_model=agent_orphan_results.Partials, dependencies=[Depends(orphan_results_read_permission)])
def agent_orphan_results_partials(job_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_orphan_results.Partials.model_validate(orphan_results.list_partials(job_id, response, session))

@app.get('/api/v1/orphan-completed-links', response_model=agent_orphan_results.CompletedLinks, dependencies=[Depends(orphan_results_read_permission)])
def agent_orphan_completed_links(request: Request, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_orphan_results.CompletedLinks.model_validate(orphan_results._completed_cleanup(request, False))

@app.get('/api/v1/orphan-completed-link-candidates', response_model=agent_music_work_links.Candidates, dependencies=[Depends(orphan_results_read_permission)])
def agent_orphan_completed_link_candidates(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_music_work_links.candidates(session)

@app.get('/api/v1/work-link-cleanup/policy', dependencies=[Depends(orphan_results_read_permission)])
def agent_work_link_cleanup_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_work_link_cleanup.policy(session)

@app.get('/api/v1/work-link-cleanup/requests/{identifier}', response_model=agent_work_link_cleanup.Receipt, dependencies=[Depends(orphan_results_read_permission)])
def agent_work_link_cleanup_get(identifier: str, session: Session = Depends(session_for_request)):
    return agent_work_link_cleanup.read(identifier,session)

@app.post('/api/v1/work-link-cleanup/requests', response_model=agent_work_link_cleanup.Receipt, dependencies=[Depends(work_link_cleanup_write_permission)])
def agent_work_link_cleanup_submit(data: agent_work_link_cleanup.Proposal, session: Session = Depends(session_for_request)):
    return agent_work_link_cleanup.submit(data,session)

@app.post('/api/v1/orphan-snapshots', response_model=agent_orphan_snapshot.Snapshot, dependencies=[Depends(orphan_results_audio_permission)])
def agent_create_orphan_snapshot(data: agent_orphan_snapshot.Proposal, request: Request, session: Session = Depends(session_for_request)):
    return agent_orphan_snapshot.begin(data, request, session)

@app.get('/api/v1/orphan-snapshots/{identifier}', response_model=agent_orphan_snapshot.Snapshot, dependencies=[Depends(orphan_results_audio_permission)])
def agent_get_orphan_snapshot(identifier: str):
    return agent_orphan_snapshot.get(identifier)

@app.get('/api/v1/orphan-snapshots/{identifier}/chunk', response_model=agent_orphan_snapshot.Chunk, dependencies=[Depends(orphan_results_audio_permission)])
def agent_read_orphan_snapshot(identifier: str, expected_sha256: str = Query(pattern=r'^[0-9a-f]{64}$'), offset: int = Query(default=0, ge=0, lt=agent_orphan_snapshot.MAX_WAV_BYTES), length: int = Query(default=65536, ge=1, le=agent_orphan_snapshot.CHUNK)):
    return agent_orphan_snapshot.read(identifier, offset, length, expected_sha256)

@app.delete('/api/v1/orphan-snapshots/{identifier}', response_model=agent_orphan_snapshot.Release, dependencies=[Depends(orphan_results_audio_permission)])
def agent_release_orphan_snapshot(identifier: str):
    return agent_orphan_snapshot.release(identifier)

@app.get('/api/v1/backup-catalog', response_model=agent_backup_catalog.Page, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_catalog_page(response: Response, offset: int = Query(default=0, ge=0, le=1000000)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_catalog.list_metadata(offset)

@app.get('/api/v1/backup-verification-leftovers', response_model=agent_backup_leftovers.Page, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_verification_leftovers(response: Response, offset: int = Query(default=0, ge=0, le=100000)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_leftovers.list_candidates(offset)

@app.get('/api/v1/backup-cleanup/policy', dependencies=[Depends(backup_catalog_permission)])
def agent_backup_cleanup_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_cleanup.policy(session)

@app.get('/api/v1/backup-uploads', response_model=agent_backup_upload.OpenUploads, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_uploads(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.list_open(session)

@app.get('/api/v1/backup-uploads/{identifier}', response_model=agent_backup_upload.Receipt, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_upload_read(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.read(session,identifier)

@app.get('/api/v1/backup-uploads/{identifier}/evidence', response_model=agent_backup_upload_evidence.Evidence, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_upload_evidence_view(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload_evidence.inspect(session,identifier)

@app.post('/api/v1/backup-uploads', response_model=agent_backup_upload.Receipt, dependencies=[Depends(backup_upload_write_permission)])
def agent_backup_upload_begin(data:agent_backup_upload.Proposal,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.begin(session,data)

@app.put('/api/v1/backup-uploads/{identifier}/part', response_model=agent_backup_upload.Receipt, dependencies=[Depends(backup_upload_write_permission)])
def agent_backup_upload_part(identifier:str,data:agent_backup_upload.Part,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.put(session,identifier,data)

@app.post('/api/v1/backup-uploads/{identifier}/complete', response_model=agent_backup_upload.Receipt, dependencies=[Depends(backup_upload_write_permission)])
def agent_backup_upload_complete(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.complete(session,identifier)

@app.post('/api/v1/backup-uploads/{identifier}/cancel', response_model=agent_backup_upload.Receipt, dependencies=[Depends(backup_upload_write_permission)])
def agent_backup_upload_cancel(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.cancel(session,identifier)

@app.get('/api/v1/backup-cleanup/requests/{identifier}', response_model=agent_backup_cleanup.Receipt, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_cleanup_read(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_cleanup.read(identifier,session)

@app.post('/api/v1/backup-cleanup/requests', response_model=agent_backup_cleanup.Receipt, dependencies=[Depends(backup_cleanup_write_permission)])
def agent_backup_cleanup_submit(data: agent_backup_cleanup.Proposal, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_cleanup.submit(data,session)


@app.get('/api/v1/restore-catalog', response_model=agent_backup_catalog.RestorePage, dependencies=[Depends(backup_catalog_permission)])
def agent_restore_catalog_page(response: Response, offset: int = Query(default=0, ge=0, le=1000000)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_catalog.list_restored(offset)


@app.get('/api/v1/backup-catalog/{backup_id}/chunk', response_model=agent_backup_bytes.Chunk, dependencies=[Depends(backup_bytes_permission)])
def agent_backup_chunk(backup_id: str, response: Response,
                       offset: int = Query(default=0, ge=0, lt=agent_backup_bytes.MAX_BYTES),
                       length: int = Query(default=65536, ge=1, le=agent_backup_bytes.CHUNK),
                       expected_version: str | None = Query(default=None, pattern=r'^[0-9a-f]{64}$')):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_bytes.read_chunk(backup_id, offset, length, expected_version)


@app.get('/api/v1/backup-creations/{identifier}', response_model=agent_backup_create.Receipt, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_creation_status(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_create.lookup(identifier, session)


@app.post('/api/v1/backup-creations', response_model=agent_backup_create.Receipt, dependencies=[Depends(backup_create_permission)])
def agent_create_backup(data: agent_backup_create.Request, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_create.create(data, session)


@app.get('/api/v1/backup-verifications/context/{identifier}', response_model=agent_backup_verify.Context, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_verify_context(identifier: str, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_verify.context(identifier)


@app.get('/api/v1/backup-verifications/{identifier}', response_model=agent_backup_verify.Receipt, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_verification_status(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_verify.lookup(identifier, session)


@app.post('/api/v1/backup-verifications', response_model=agent_backup_verify.Receipt, dependencies=[Depends(backup_verify_permission)])
def agent_verify_backup(data: agent_backup_verify.Request, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_verify.verify(data, session)


@app.get('/api/v1/backup-restores/{identifier}', response_model=agent_backup_restore.Receipt, dependencies=[Depends(backup_catalog_permission)])
def agent_backup_restore_status(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_restore.lookup(identifier, session)


@app.post('/api/v1/backup-restores', response_model=agent_backup_restore.Receipt, dependencies=[Depends(backup_restore_permission)])
def agent_restore_backup(data: agent_backup_restore.Request, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_backup_restore.restore(data, session)


@app.get('/api/v1/dataset-selection/context',response_model=agent_dataset_bridge.Context,dependencies=[Depends(dataset_selection_read_permission)])
def agent_dataset_context(response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_dataset_bridge.call('context')


@app.get('/api/v1/dataset-selection/requests/{identifier}',response_model=agent_dataset_journal.Receipt,dependencies=[Depends(dataset_selection_read_permission)])
def agent_dataset_request(identifier:str,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_dataset_bridge.call('get',identifier=identifier)


@app.post('/api/v1/dataset-selection/requests',response_model=agent_dataset_journal.Receipt,dependencies=[Depends(dataset_selection_write_permission)])
def agent_dataset_propose(data:agent_dataset_journal.Proposal,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_dataset_bridge.call('propose',proposal=data)


@app.post('/api/v1/dataset-selection/requests/{identifier}/execute',response_model=agent_dataset_journal.Receipt,dependencies=[Depends(dataset_selection_write_permission)])
def agent_dataset_execute(identifier:str,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_dataset_bridge.call('execute',identifier=identifier)


class AgentPluginInspect(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    path:str=Field(min_length=1,max_length=4096)

@app.get('/api/v1/plugin-registry/context',response_model=agent_plugin_bridge.Context,dependencies=[Depends(plugin_registry_read_permission)])
def agent_plugin_context(response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_plugin_bridge.call('context')

@app.post('/api/v1/plugin-registry/inspect',response_model=agent_plugin_bridge.Inspection,dependencies=[Depends(plugin_inspect_permission)])
def agent_plugin_inspect(data:AgentPluginInspect,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_plugin_bridge.call('inspect',path=data.path)

@app.get('/api/v1/plugin-registry/requests/{identifier}',response_model=agent_plugin_journal.Receipt,dependencies=[Depends(plugin_registry_read_permission)])
def agent_plugin_request(identifier:str,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_plugin_bridge.call('get',identifier=identifier)

@app.post('/api/v1/plugin-registry/requests',response_model=agent_plugin_journal.Receipt,dependencies=[Depends(plugin_registry_write_permission)])
def agent_plugin_propose(data:agent_plugin_journal.Proposal,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_plugin_bridge.call('propose',proposal=data)

@app.post('/api/v1/plugin-registry/requests/{identifier}/execute',response_model=agent_plugin_journal.Receipt,dependencies=[Depends(plugin_registry_write_permission)])
def agent_plugin_execute(identifier:str,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_plugin_bridge.call('execute',identifier=identifier)


@app.get('/api/v1/models/license-requests/{identifier}',response_model=agent_model_license.Receipt,dependencies=[Depends(models_license_read_permission)])
def agent_model_license_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_model_license.lookup(identifier,session)


@app.post('/api/v1/models/license-requests',response_model=agent_model_license.Receipt,dependencies=[Depends(models_license_request_permission)])
def agent_model_license_propose(data:agent_model_license.Proposal,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_model_license.propose(data,session)


@app.get('/api/v1/model-transfers/context',response_model=agent_model_transfer_bridge.Context,dependencies=[Depends(model_transfer_read_permission)])
def agent_model_transfer_context(response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_model_transfer_bridge.call('context')


@app.post('/api/v1/providers/{provider}/credential-status',response_model=agent_provider_status.Status,dependencies=[Depends(provider_status_permission)])
def agent_provider_credential_status(provider:agent_provider_status.Provider,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_provider_status.call(provider)


@app.post('/api/v1/providers/{provider}/credential-context',response_model=agent_provider_status.agent_provider_credential_context.Context,dependencies=[Depends(provider_status_permission)])
def agent_provider_credential_context(provider:agent_provider_status.Provider,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_provider_status.call_context(provider)


@app.get('/api/v1/provider-changes/policy/{action}',dependencies=[Depends(provider_status_permission)])
def agent_provider_change_policy(action:agent_provider_changes.Action,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_provider_changes.policy(session,action)


@app.get('/api/v1/provider-changes/capabilities',dependencies=[Depends(provider_status_permission)])
def agent_provider_change_capabilities(response:Response):
    response.headers['Cache-Control']='private, no-store'
    try:agent_provider_changes_api.verify_bridge();available=True
    except HTTPException:available=False
    return {'direct_delivery_available':available,'protected_login_supported':False}


@app.get('/api/v1/provider-changes/requests/{identifier}',response_model=agent_provider_changes.Review,dependencies=[Depends(provider_status_permission)])
def agent_provider_change_lookup(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_provider_changes.lookup(identifier,session)


@app.post('/api/v1/provider-changes/save',response_model=agent_provider_changes.Review,dependencies=[Depends(provider_credential_save_permission)],
          openapi_extra={'requestBody':{'required':True,'content':{'application/json':{'schema':agent_provider_changes.Proposal.model_json_schema()}}}})
def agent_provider_change_save(data:agent_provider_changes.Proposal=Depends(agent_provider_changes_api.proposal_body),session:Session=Depends(session_for_request)):
    if data.action!='save':raise HTTPException(422,'Neplatná akce.')
    return agent_provider_changes.submit(data,session)


@app.post('/api/v1/provider-changes/delete',response_model=agent_provider_changes.Review,dependencies=[Depends(provider_credential_delete_permission)],
          openapi_extra={'requestBody':{'required':True,'content':{'application/json':{'schema':agent_provider_changes.Proposal.model_json_schema()}}}})
def agent_provider_change_delete(data:agent_provider_changes.Proposal=Depends(agent_provider_changes_api.proposal_body),session:Session=Depends(session_for_request)):
    if data.action!='delete':raise HTTPException(422,'Neplatná akce.')
    return agent_provider_changes.submit(data,session)


@app.post('/api/v1/provider-changes/{identifier}/save',response_model=agent_provider_changes.Review,dependencies=[Depends(provider_credential_save_permission)],
          openapi_extra={'requestBody':{'required':True,'content':{'application/json':{'schema':{'type':'object','additionalProperties':False,
                         'required':['key'],'properties':{'key':{'type':'string','format':'password','writeOnly':True,'maxLength':4096}}}}}}})
def agent_provider_change_execute_save(identifier:str,data:dict=Depends(agent_provider_changes_api.save_body),session:Session=Depends(session_for_request)):
    if agent_provider_changes.lookup(identifier,session).proposal.action!='save':raise HTTPException(409,'Akce neodpovídá žádosti.')
    return agent_provider_changes_api.execute(identifier,data['key'],session)


@app.post('/api/v1/provider-changes/{identifier}/delete',response_model=agent_provider_changes.Review,dependencies=[Depends(provider_credential_delete_permission)])
def agent_provider_change_execute_delete(identifier:str,session:Session=Depends(session_for_request)):
    if agent_provider_changes.lookup(identifier,session).proposal.action!='delete':raise HTTPException(409,'Akce neodpovídá žádosti.')
    return agent_provider_changes_api.execute(identifier,None,session)


@app.get('/api/v1/model-transfers/{identifier}',response_model=agent_model_transfer_journal.Receipt,dependencies=[Depends(model_transfer_read_permission)])
def agent_model_transfer_status(identifier:str,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_model_transfer_bridge.call('get',identifier=identifier)


def _model_transfer_propose(data,operation,response):
    response.headers['Cache-Control']='private, no-store'
    if data.operation!=operation:raise HTTPException(422,'Operace neodpovídá oprávnění.')
    return agent_model_transfer_bridge.call('propose',proposal=data)


@app.post('/api/v1/model-transfers/download',response_model=agent_model_transfer_journal.Receipt,dependencies=[Depends(model_download_permission)])
def agent_model_download_propose(data:agent_model_transfer_journal.Proposal,response:Response):return _model_transfer_propose(data,'download',response)


@app.post('/api/v1/model-transfers/import',response_model=agent_model_transfer_journal.Receipt,dependencies=[Depends(model_import_permission)])
def agent_model_import_propose(data:agent_model_transfer_journal.Proposal,response:Response):return _model_transfer_propose(data,'import',response)


def _model_transfer_execute(identifier,operation,response):
    response.headers['Cache-Control']='private, no-store'
    current=agent_model_transfer_bridge.call('get',identifier=identifier)
    if current.operation!=operation:raise HTTPException(403,'Operace neodpovídá oprávnění.')
    return agent_model_transfer_bridge.call('execute',identifier=identifier)


@app.post('/api/v1/model-transfers/{identifier}/execute-download',response_model=agent_model_transfer_journal.Receipt,dependencies=[Depends(model_download_permission)])
def agent_model_download_execute(identifier:str,response:Response):return _model_transfer_execute(identifier,'download',response)


@app.post('/api/v1/model-transfers/{identifier}/execute-import',response_model=agent_model_transfer_journal.Receipt,dependencies=[Depends(model_import_permission)])
def agent_model_import_execute(identifier:str,response:Response):return _model_transfer_execute(identifier,'import',response)


@app.post('/api/v1/model-transfers/{identifier}/cancel',response_model=agent_model_transfer_journal.Receipt,dependencies=[Depends(model_transfer_cancel_permission)])
def agent_model_transfer_cancel(identifier:str,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_model_transfer_bridge.call('cancel',identifier=identifier)


@app.get('/api/v1/alert-thresholds', response_model=alerts.ThresholdInput, dependencies=[Depends(alerts_read_permission)])
def agent_alert_thresholds(response: Response, session: Session = Depends(session_for_request)):
    return alerts.get_thresholds(response, session)


@app.get('/api/v1/alert-settings-requests/{identifier}', response_model=agent_alert_settings.Receipt, dependencies=[Depends(alerts_read_permission)])
def agent_alert_settings_request(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_alert_settings.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/alert-thresholds/requests', response_model=agent_alert_settings.Receipt, dependencies=[Depends(alerts_write_permission)])
def agent_change_alert_thresholds(data: agent_alert_settings.ThresholdChange, session: Session = Depends(session_for_request)):
    return agent_alert_settings.change_thresholds(data, session)


@app.post('/api/v1/obs-alert-history/settings/requests', response_model=agent_alert_settings.Receipt, dependencies=[Depends(obs_monitor_write_permission)])
def agent_change_obs_monitor(data: agent_alert_settings.MonitorChange, session: Session = Depends(session_for_request)):
    return agent_alert_settings.change_monitor(data, session)


@app.get('/api/v1/agent-review-summary',response_model=agent_pending_summary.Summary,dependencies=[Depends(alerts_read_permission)])
def agent_review_summary(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_pending_summary.collect(session)


@app.get('/api/v1/alerts', response_model=agent_statistics.AlertSnapshot, dependencies=[Depends(alerts_read_permission)])
def agent_alerts(response: Response, session: Session = Depends(session_for_request)):
    return alerts.alerts(response, session)


@app.get('/api/v1/alert-history', response_model=agent_statistics.AlertHistory, dependencies=[Depends(alerts_read_permission)])
def agent_alert_history(response: Response, before: int | None = Query(default=None, ge=1, le=2**53-1),
                        limit: int = Query(default=25, ge=1, le=25), session: Session = Depends(session_for_request)):
    return alert_history.history(response, before=before, limit=limit, session=session)


@app.get('/api/v1/obs-alert-history', response_model=agent_statistics.ObsAlertHistory, dependencies=[Depends(alerts_read_permission)])
def agent_obs_alert_history(response: Response, before: int | None = Query(default=None, ge=1, le=2**53-1),
                            limit: int = Query(default=25, ge=1, le=25), session: Session = Depends(session_for_request)):
    return obs_alert_history.history(response, before=before, limit=limit, session=session)


@app.get('/api/v1/live-alert-history', response_model=agent_statistics.LiveAlertHistory, dependencies=[Depends(alerts_read_permission)])
def agent_live_alert_history(response: Response, before: int | None = Query(default=None, ge=1, le=2**53-1),
                             limit: int = Query(default=25, ge=1, le=25), session: Session = Depends(session_for_request)):
    return live_alert_history.history(response, before=before, limit=limit, session=session)


@app.get('/api/v1/playlist', dependencies=[Depends(playlist_permission)])
def read_playlist(response: Response, session: Session = Depends(session_for_request)):
    return get_playlist(response, session)


@app.get('/api/v1/playlist/preview', response_model=PlaylistPreviewView, dependencies=[Depends(playlist_permission)])
def read_playlist_preview(response: Response, limit: int = Query(default=3, ge=1, le=10),
                          after: str | None = Query(default=None, max_length=36),
                          session: Session = Depends(session_for_request)):
    return preview_playlist(response, limit=limit, after=after, session=session)


@app.get('/api/v1/playlist/rules', dependencies=[Depends(playlist_permission)])
def read_playlist_rules(response: Response, session: Session = Depends(session_for_request)):
    return get_rules(response, session)


@app.get('/api/v1/playlist/rules/agent-policy', dependencies=[Depends(playlist_permission)])
def agent_rule_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_playlist_rules.policy(session)


@app.get('/api/v1/playlist/rules/requests/{identifier}', response_model=agent_playlist_rules.RequestView, dependencies=[Depends(playlist_permission)])
def agent_rule_request(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_playlist_rules.lookup(identifier, session)


@app.post('/api/v1/playlist/rules/requests', response_model=agent_playlist_rules.RequestView, dependencies=[Depends(playlist_rules_write_permission)])
def agent_submit_rule_request(data: agent_playlist_rules.RequestInput, session: Session = Depends(session_for_request)):
    return agent_playlist_rules.submit(data, session)


@app.get('/api/v1/playlist/entries/agent-policy', dependencies=[Depends(playlist_permission)])
def agent_entry_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_playlist_changes.policy(session)


@app.get('/api/v1/playlist/entry-requests/{identifier}', response_model=agent_playlist_changes.ChangeView, dependencies=[Depends(playlist_permission)])
def agent_entry_request(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_playlist_changes.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/playlist/entry-requests', response_model=agent_playlist_changes.ChangeView, dependencies=[Depends(playlist_write_permission)])
def agent_submit_entry_request(data: agent_playlist_changes.ChangeInput, session: Session = Depends(session_for_request)):
    return agent_playlist_changes.submit(data, session)


@app.get('/api/v1/obs/status', response_model=agent_obs_status.StatusView, dependencies=[Depends(obs_status_permission)])
async def agent_read_obs_status(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return await agent_obs_status.read_status()


@app.post('/api/v1/obs/direct-status', response_model=agent_obs_status.DirectStatusView, dependencies=[Depends(obs_direct_status_permission)])
async def agent_read_obs_direct_status(data: ObsCheckInput, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return await agent_obs_status.read_direct_status(data)


@app.get('/api/v1/obs/output-profile', response_model=agent_obs_output.View, dependencies=[Depends(obs_output_read_permission)])
async def agent_read_obs_output(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return await agent_obs_output.inspect()


@app.get('/api/v1/obs/vst/sources', response_model=agent_obs_vst.Sources, dependencies=[Depends(obs_vst_read_permission)])
async def agent_read_obs_vst_sources(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return await agent_obs_vst.read(None)


@app.post('/api/v1/obs/vst/inspect', response_model=agent_obs_vst.Inspection, dependencies=[Depends(obs_vst_read_permission)])
async def agent_inspect_obs_vst_source(data: agent_obs_vst.InspectInput, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return await agent_obs_vst.read(data)


@app.get('/api/v1/obs-scene-creation/capabilities', response_model=agent_obs_scene_create.Capabilities, dependencies=[Depends(obs_scene_create_read_permission)])
async def agent_obs_scene_create_capabilities(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        return await agent_obs_scene_create.capabilities()
    except ObsProblem:
        raise HTTPException(502, 'Podporované zdroje OBS nelze bezpečně načíst.') from None


@app.get('/api/v1/obs-scene-creation/policy', dependencies=[Depends(obs_scene_create_read_permission)])
def agent_obs_scene_create_policy(response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_obs_scene_create_review.policy(session)


@app.get('/api/v1/obs-scene-creation/requests/{identifier}', response_model=agent_obs_scene_create_review.Review, dependencies=[Depends(obs_scene_create_read_permission)])
def agent_obs_scene_create_status(identifier: str, response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_obs_scene_create_review.lookup(_canonical_id(identifier), session)


@app.post('/api/v1/obs-scene-creation/requests', response_model=agent_obs_scene_create_review.Review, dependencies=[Depends(obs_scene_create_write_permission)])
async def agent_obs_scene_create_request(data: agent_obs_scene_create.Proposal, session: Session=Depends(session_for_request)):
    try:
        return await agent_obs_scene_create_review.submit(data, session)
    except ObsProblem:
        raise HTTPException(502, 'Náhled OBS scény nelze ověřit.') from None


@app.post('/api/v1/obs-scene-creation/requests/{identifier}/execute', response_model=agent_obs_scene_create_review.Review, dependencies=[Depends(obs_scene_create_write_permission)])
async def agent_obs_scene_create_execute(identifier: str, session: Session=Depends(session_for_request)):
    receipt, prepared = agent_obs_scene_create_review.claim(_canonical_id(identifier), session)
    if prepared is None:
        return receipt
    try:
        result = await agent_obs_scene_create.execute(prepared, session)
        session.rollback()
        return agent_obs_scene_create_review.finish(identifier, result['outcome'], session)
    except BaseException:
        session.rollback()
        agent_obs_scene_create_review.finish(identifier, None, session)
        raise


@app.get('/api/v1/obs/vst/policy', dependencies=[Depends(obs_vst_read_permission)])
def agent_obs_vst_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_obs_vst_control.policy(session)


@app.get('/api/v1/obs/vst/dialog-policy', dependencies=[Depends(obs_vst_read_permission)])
def agent_obs_vst_dialog_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_obs_vst_control.policy(session,'open_dialog')


@app.get('/api/v1/obs/vst/requests/{identifier}', response_model=agent_obs_vst_control.Review, dependencies=[Depends(obs_vst_read_permission)])
def agent_obs_vst_request_status(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return agent_obs_vst_control.lookup(_canonical_id(identifier),session)


@app.post('/api/v1/obs/vst/requests', response_model=agent_obs_vst_control.Review, dependencies=[Depends(obs_vst_write_permission)])
async def agent_obs_vst_request(data: agent_obs_vst_control.Proposal, session: Session = Depends(session_for_request)):
    return await agent_obs_vst_control.submit(data,session)


@app.post('/api/v1/obs/vst/requests/{identifier}/execute', response_model=agent_obs_vst_control.Review, dependencies=[Depends(obs_vst_write_permission)])
async def agent_obs_vst_execute(identifier: str, session: Session = Depends(session_for_request)):
    receipt,claimed,fingerprint,dataset=agent_obs_vst_control.claim(_canonical_id(identifier),session)
    if not claimed:return receipt
    try:
        if not compare_digest(dataset,agent_obs_vst_control._dataset(session)):
            raise HTTPException(409,'Datová sada se změnila.')
        session.rollback()
        result=await agent_obs_vst_control.execute(receipt,fingerprint)
        session.rollback();return agent_obs_vst_control.finish(identifier,result,session)
    except BaseException:
        session.rollback();agent_obs_vst_control.finish(identifier,None,session)
        raise


@app.post('/api/v1/obs/vst/dialog-requests', response_model=agent_obs_vst_control.Review, dependencies=[Depends(obs_vst_dialog_permission)])
async def agent_obs_vst_dialog_request(data: agent_obs_vst_control.DialogProposal, session: Session = Depends(session_for_request)):
    return await agent_obs_vst_control.submit(data,session)


@app.post('/api/v1/obs/vst/dialog-requests/{identifier}/execute', response_model=agent_obs_vst_control.Review, dependencies=[Depends(obs_vst_dialog_permission)])
async def agent_obs_vst_dialog_execute(identifier: str, session: Session = Depends(session_for_request)):
    receipt,claimed,fingerprint,dataset=agent_obs_vst_control.claim(_canonical_id(identifier),session,'open_dialog')
    if not claimed:return receipt
    try:
        if not compare_digest(dataset,agent_obs_vst_control._dataset(session)):
            raise HTTPException(409,'Datová sada se změnila.')
        session.rollback()
        result=await agent_obs_vst_control.execute(receipt,fingerprint)
        session.rollback();return agent_obs_vst_control.finish(identifier,result,session)
    except BaseException:
        session.rollback();agent_obs_vst_control.finish(identifier,None,session)
        raise


@app.get('/api/v1/playback/status', dependencies=[Depends(playback_read_permission)])
def agent_playback_status(response: Response, session: Session = Depends(session_for_request)):
    return current_report(response, session)


@app.post('/api/v1/playback/lease/acquire', dependencies=[Depends(playback_permission)])
def agent_acquire_playback(response: Response, session: Session = Depends(session_for_request)):
    return acquire_playback(response, session)


@app.post('/api/v1/playback/lease/heartbeat', dependencies=[Depends(playback_permission)])
def agent_heartbeat_playback(data: PlaybackReport, response: Response, session: Session = Depends(session_for_request)):
    if data.play_id is not None or data.local_player is not None:
        raise HTTPException(422, 'Toto oprávnění nezapisuje historii ani stav místního přehrávače.')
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


@app.get('/api/v1/playlist/entries/{entry_id}/audio', operation_id='read_audio_api_v1_playlist_entries__entry_id__audio_get', dependencies=[Depends(audio_permission)])
@app.head('/api/v1/playlist/entries/{entry_id}/audio', operation_id='read_audio_api_v1_playlist_entries__entry_id__audio_head', dependencies=[Depends(audio_permission)])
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


@app.get('/api/v1/scene-library-policy',dependencies=[Depends(scenes_permission)])
def scene_library_policy(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_scene_library.policy(session)


@app.get('/api/v1/scene-library-requests/{identifier}',response_model=agent_scene_library.Review,dependencies=[Depends(scenes_permission)])
def get_scene_library_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_scene_library.lookup(_canonical_id(identifier),session)


@app.post('/api/v1/scenes/{scene_id}/change-requests',response_model=agent_scene_library.Review,dependencies=[Depends(scenes_write_permission)])
def request_scene_library_change(scene_id:str,data:agent_scene_library.Proposal,session:Session=Depends(session_for_request)):
    return agent_scene_library.submit(_canonical_id(scene_id),data,session)


@app.get('/api/v1/visual/scenes/{scene_id}', dependencies=[Depends(visual_permission)])
def read_visual_scene(scene_id: str, session: Session = Depends(session_for_request)):
    configured = visual_scene_id()
    if scene_id != configured: raise HTTPException(404, 'Scéna nebyla nalezena.')
    session.execute(text('BEGIN'))
    return _scene(session, configured)


@app.get('/api/v1/visual/assets/{asset_id}/content', operation_id='read_visual_asset_api_v1_visual_assets__asset_id__content_get', dependencies=[Depends(visual_permission)])
@app.head('/api/v1/visual/assets/{asset_id}/content', operation_id='read_visual_asset_api_v1_visual_assets__asset_id__content_head', dependencies=[Depends(visual_permission)])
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




@app.get('/api/v1/feed-delete-policy', dependencies=[Depends(news_permission)])
def read_agent_feed_delete_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'; return agent_feed_delete.policy(session)

@app.get('/api/v1/feed-delete-requests/{identifier}', response_model=agent_feed_delete.Review, dependencies=[Depends(news_permission)])
def read_agent_feed_delete_request(identifier: str, session: Session = Depends(session_for_request)):
    return agent_feed_delete.lookup(_canonical_id(identifier), session)

@app.post('/api/v1/feeds/{feed_id}/delete-requests', response_model=agent_feed_delete.Review, dependencies=[Depends(feed_delete_permission)])
def create_agent_feed_delete_request(feed_id: str, data: agent_feed_delete.Proposal, session: Session = Depends(session_for_request)):
    return agent_feed_delete.submit(_canonical_id(feed_id), data, session)


@app.get('/api/v1/opml/policy', dependencies=[Depends(opml_read_permission)])
def read_agent_opml_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'; return agent_opml.policy(session)

@app.post('/api/v1/opml/preview', response_model=agent_opml.Snapshot, dependencies=[Depends(opml_read_permission)])
async def preview_agent_opml(request: Request, response: Response, session: Session = Depends(session_for_request)):
    data=await agent_prompt_transfer.parse_request(request,agent_opml.Input)
    response.headers['Cache-Control']='private, no-store'
    return agent_opml.preview(data,session)

@app.post('/api/v1/opml/requests', response_model=agent_opml.Review, dependencies=[Depends(opml_write_permission)])
async def submit_agent_opml(request: Request, session: Session = Depends(session_for_request)):
    data=await agent_prompt_transfer.parse_request(request,agent_opml.Proposal)
    return agent_opml.submit(data,session)

@app.get('/api/v1/opml/requests/{identifier}', response_model=agent_opml.Review, dependencies=[Depends(opml_read_permission)])
def read_agent_opml_request(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'; return agent_opml.lookup(_canonical_id(identifier),session)

@app.get('/api/v1/opml/export', response_model=agent_opml.ExportChunk, dependencies=[Depends(opml_read_permission)])
def export_agent_opml(response: Response, offset: int = Query(default=0,ge=0,le=agent_opml.MAX_EXPORT), expected_hash: str | None = Query(default=None,pattern=r'^[0-9a-f]{64}$'), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'; return agent_opml.export(offset,expected_hash,session)


@app.get('/api/v1/feed-conflict-policy', dependencies=[Depends(news_permission)])
def read_agent_conflict_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_feed_conflict.policy(session)

@app.get('/api/v1/feeds/{feed_id}/conflicts/{conflict_id}/action-context', response_model=agent_feed_conflict.Context, dependencies=[Depends(news_permission)])
def read_agent_conflict_context(feed_id: str, conflict_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN'))
    return agent_feed_conflict.context(_canonical_id(feed_id),_canonical_id(conflict_id),session)

@app.get('/api/v1/feed-conflict-requests/{identifier}', response_model=agent_feed_conflict.Review, dependencies=[Depends(news_permission)])
def read_agent_conflict_request(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_feed_conflict.lookup(_canonical_id(identifier),session)

@app.post('/api/v1/feeds/{feed_id}/conflicts/{conflict_id}/requests', response_model=agent_feed_conflict.Review, dependencies=[Depends(feed_conflict_write_permission)])
def submit_agent_conflict(feed_id: str, conflict_id: str, data: agent_feed_conflict.Proposal, session: Session = Depends(session_for_request)):
    return agent_feed_conflict.submit(_canonical_id(feed_id),_canonical_id(conflict_id),data,session)


@app.get('/api/v1/playback/local-status', dependencies=[Depends(playback_read_permission)])
def agent_local_player_status(response: Response, session: Session = Depends(session_for_request)):
    return local_status(response,session)


@app.get('/api/v1/playback/local-control/context', dependencies=[Depends(playback_read_permission)])
def agent_local_control_context(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN'));return agent_local_control.context(session)

@app.get('/api/v1/playback/local-control/policy', dependencies=[Depends(playback_read_permission)])
def agent_local_control_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_local_control.policy(session)

@app.get('/api/v1/playback/local-control/requests/{identifier}', response_model=agent_local_control.Review, dependencies=[Depends(playback_read_permission)])
def agent_local_control_request(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_local_control.lookup(_canonical_id(identifier),session)

@app.post('/api/v1/playback/local-control/requests', response_model=agent_local_control.Review, dependencies=[Depends(local_control_permission)])
def agent_local_control_submit(data: agent_local_control.Proposal, session: Session = Depends(session_for_request)):
    return agent_local_control.submit(data,session)


@app.get('/api/v1/playback/local-start/context', dependencies=[Depends(playback_read_permission)])
def agent_local_start_context(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN'));return agent_local_start.context(session)

@app.get('/api/v1/playback/local-start/requests/{identifier}', response_model=agent_local_start.Review, dependencies=[Depends(playback_read_permission)])
def agent_local_start_request(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_local_start.lookup(_canonical_id(identifier),session)

@app.post('/api/v1/playback/local-start/requests', response_model=agent_local_start.Review, dependencies=[Depends(local_control_permission)])
def agent_local_start_submit(data: agent_local_start.Proposal, session: Session = Depends(session_for_request)):
    return agent_local_start.submit(data,session)


@app.get('/api/v1/playlist/local-export', response_model=agent_local_m3u.Export, dependencies=[Depends(local_m3u_permission)])
def agent_local_m3u_export(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_local_m3u.export(session)


@app.get('/api/v1/hls-bridge/status', response_model=agent_hls_status.Context, dependencies=[Depends(hls_status_permission)])
def agent_hls_bridge_status(response: Response):
    response.headers['Cache-Control']='private, no-store';return agent_hls_status.context()


@app.get('/api/v1/visual-bridge/status', response_model=agent_visual_bridge_status.Context, dependencies=[Depends(visual_bridge_status_permission)])
def agent_visual_bridge_status_read(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_visual_bridge_status.context()


@app.get('/api/v1/visual-control/policy/{action}', dependencies=[Depends(visual_bridge_status_permission)])
def agent_visual_control_policy(action: agent_visual_control.Action, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_visual_control.policy(session, action)


@app.get('/api/v1/visual-control/requests/{identifier}', response_model=agent_visual_control.Review, dependencies=[Depends(visual_bridge_status_permission)])
def agent_visual_control_lookup(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_visual_control.lookup(identifier, session)


@app.post('/api/v1/visual-control/requests', response_model=agent_visual_control.Review)
def agent_visual_control_request(data: agent_visual_control.Proposal, request: Request, session: Session = Depends(session_for_request)):
    _authorized(request, 'visual_bridge_start' if data.action == 'start' else 'visual_bridge_stop')
    return agent_visual_control.submit(data, session)


@app.post('/api/v1/visual-control/execute', response_model=agent_visual_control.Review)
def agent_visual_control_execute(data: agent_visual_control_api.Execution, request: Request, session: Session = Depends(session_for_request)):
    _authorized(request, 'visual_bridge_start' if data.action == 'start' else 'visual_bridge_stop')
    return agent_visual_control_api.execute(data, session)

@app.get('/api/v1/hls-bridge/capabilities', response_model=agent_hls_status.CapabilitiesSample, dependencies=[Depends(hls_status_permission)])
def agent_hls_bridge_capabilities(response: Response):
    response.headers['Cache-Control']='private, no-store';return agent_hls_status.capabilities()

@app.get('/api/v1/hls-bridge/manifest', response_model=agent_hls_status.ManifestSample, dependencies=[Depends(hls_status_permission)])
def agent_hls_bridge_manifest(response: Response):
    response.headers['Cache-Control']='private, no-store';return agent_hls_status.manifest()

@app.get('/api/v1/hls-bridge/live', response_model=agent_hls_status.LiveSample, dependencies=[Depends(hls_status_permission)])
def agent_hls_bridge_live(response: Response):
    response.headers['Cache-Control']='private, no-store';return agent_hls_status.live()

@app.get('/api/v1/hls-bridge/control', response_model=agent_hls_status.ControlSample, dependencies=[Depends(hls_status_permission)])
def agent_hls_bridge_control(response: Response):
    response.headers['Cache-Control']='private, no-store';return agent_hls_status.control()

@app.get('/api/v1/hls-bridge/effect-control', response_model=agent_hls_status.EffectControlSample, dependencies=[Depends(hls_status_permission)])
def agent_hls_bridge_effect_control(response: Response):
    response.headers['Cache-Control']='private, no-store';return agent_hls_status.effect_control()

@app.get('/api/v1/hls-bridge/effect-status', response_model=agent_hls_status.EffectStatusSample, dependencies=[Depends(hls_status_permission)])
def agent_hls_bridge_effect_status(response: Response):
    response.headers['Cache-Control']='private, no-store';return agent_hls_status.effect_status()


def _hls_action_scope(action):
    return {'start':'hls_start','stop':'hls_stop','skip':'hls_skip','effect-bypass':'hls_effect'}[action]

@app.get('/api/v1/hls-control/policy/{action}', dependencies=[Depends(hls_status_permission)])
def agent_hls_policy(action: agent_hls_control.Action, response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_hls_control.policy(session,action)

@app.get('/api/v1/hls-control/requests/{identifier}', response_model=agent_hls_control.Review, dependencies=[Depends(hls_status_permission)])
def agent_hls_request_status(identifier: str, response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_hls_control.lookup(identifier,session)

@app.post('/api/v1/hls-control/requests', response_model=agent_hls_control.Review)
def agent_hls_request(data: agent_hls_control.Proposal, request: Request, session: Session=Depends(session_for_request)):
    _authorized(request,_hls_action_scope(data.action));return agent_hls_control.submit(data,session)

@app.post('/api/v1/hls-control/execute', response_model=agent_hls_control.Review)
def agent_hls_execute(data: agent_hls_control.Execution, request: Request, session: Session=Depends(session_for_request)):
    _authorized(request,_hls_action_scope(data.action));return agent_hls_control.execute(data,session)


def acestep_settings_read_permission(request: Request):
    _authorized(request,'acestep_settings_read')

@app.get('/api/v1/models/acestep/saved-settings',response_model=agent_acestep_settings.SavedSettings,dependencies=[Depends(acestep_settings_read_permission)])
def agent_acestep_saved_settings(response: Response):
    response.headers['Cache-Control']='private, no-store';return agent_acestep_settings.read()


@app.get('/api/v1/models/acestep/policy',dependencies=[Depends(acestep_settings_read_permission)])
def agent_acestep_policy(response:Response):
    response.headers['Cache-Control']='private, no-store'
    state=agent_acestep_dispatch.call(agent_acestep_journal.read);return {'revision':state.policy_revision,'mode':state.mode}

@app.get('/api/v1/models/acestep/requests/{identifier}',response_model=agent_acestep_journal.Receipt,dependencies=[Depends(acestep_settings_read_permission)])
def agent_acestep_request_status(identifier:str,response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_acestep_dispatch.call(lambda:agent_acestep_journal.get(identifier))

@app.post('/api/v1/models/acestep/requests',response_model=agent_acestep_journal.Receipt)
def agent_acestep_submit(data:agent_acestep_journal.Proposal,request:Request):
    _authorized(request,'acestep_settings_write');return agent_acestep_dispatch.call(lambda:agent_acestep_journal.propose(data))

@app.post('/api/v1/models/acestep/requests/{identifier}/execute',response_model=agent_acestep_journal.Receipt)
def agent_acestep_execute(identifier:str,request:Request):
    _authorized(request,'acestep_settings_write');return agent_acestep_dispatch.dispatch(identifier)


def models_read_permission(request: Request):
    _authorized(request,'models_read')


def model_removal_read_permission(request: Request):
    _authorized(request, 'model_removal_read')


def model_removal_write_permission(request: Request):
    _authorized(request, 'model_removal_write')


@app.get('/api/v1/models/managed-removal-context/{model}', response_model=agent_model_removal_context.Context,
         dependencies=[Depends(model_removal_read_permission)])
def agent_managed_model_removal_context(model: agent_model_removal_context.ModelId, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_model_removal_context.snapshot(model, session)


@app.get('/api/v1/vst3-inventory/status',response_model=agent_vst3_inventory.Status,dependencies=[Depends(vst3_status_permission)])
def agent_vst3_status(response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_vst3_inventory.call('status')


@app.get('/api/v1/vst3-inventory/snapshots',response_model=agent_vst3_inventory.Page,dependencies=[Depends(vst3_snapshot_read_permission)])
def agent_vst3_snapshots(response:Response):
    response.headers['Cache-Control']='private, no-store';return agent_vst3_inventory.call('snapshots')


@app.get('/api/v1/session-requests/policy', dependencies=[Depends(session_read_permission)])
def agent_session_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return agent_sessions.policy(session)


@app.get('/api/v1/session-requests/{identifier}', response_model=agent_sessions.Review, dependencies=[Depends(session_read_permission)])
def agent_session_lookup(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return agent_sessions.lookup(identifier, session)


@app.post('/api/v1/session-requests/observe', response_model=agent_sessions.Review, dependencies=[Depends(session_read_permission)])
def agent_session_observe(data: agent_sessions.Proposal, session: Session = Depends(session_for_request)):
    if data.action != 'observe': raise HTTPException(422, 'Neplatná akce.')
    return agent_sessions.submit(data, session)


@app.post('/api/v1/session-requests/revoke', response_model=agent_sessions.Review, dependencies=[Depends(session_revoke_permission)])
def agent_session_revoke(data: agent_sessions.Proposal, session: Session = Depends(session_for_request)):
    if data.action != 'revoke': raise HTTPException(422, 'Neplatná akce.')
    return agent_sessions.submit(data, session)


@app.get('/api/v1/model-removal/policy', dependencies=[Depends(model_removal_read_permission)])
def agent_model_removal_policy(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return agent_model_removal.policy(session)


@app.get('/api/v1/model-removal/requests/{identifier}',response_model=agent_model_removal.Review,dependencies=[Depends(model_removal_read_permission)])
def agent_model_removal_lookup(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return agent_model_removal.lookup(identifier,session)


@app.post('/api/v1/model-removal/requests',response_model=agent_model_removal.Review,dependencies=[Depends(model_removal_write_permission)])
def agent_model_removal_request(data: agent_model_removal.Proposal, session: Session = Depends(session_for_request)):
    return agent_model_removal.submit(data,session)


@app.post('/api/v1/model-removal/execute',response_model=agent_model_removal.Review,dependencies=[Depends(model_removal_write_permission)])
def agent_model_removal_execute(data: agent_model_removal_api.Execution, session: Session = Depends(session_for_request)):
    return agent_model_removal_api.execute(data,session)

@app.get('/api/v1/models/runtime', response_model=agent_model_status.RuntimeStatus, dependencies=[Depends(models_read_permission)])
def agent_models_runtime(response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN'));return agent_model_status.snapshot(session)


@app.get('/api/v1/models/source-policy', dependencies=[Depends(models_read_permission)])
def agent_model_source_policy(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_model_selection.policy(session)

@app.get('/api/v1/models/source-requests/{identifier}',response_model=agent_model_selection.Review,dependencies=[Depends(models_read_permission)])
def agent_model_source_request_status(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_model_selection.lookup(identifier,session)

@app.post('/api/v1/models/source-requests',response_model=agent_model_selection.Review)
def agent_model_source_request(data:agent_model_selection.Proposal,request:Request,session:Session=Depends(session_for_request)):
    _authorized(request,'models_write');return agent_model_selection.submit(data,session)


@app.get('/api/v1/models/verify-requests/{identifier}', response_model=agent_model_verify.Receipt, dependencies=[Depends(models_read_permission)])
def agent_model_verify_status(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_model_verify.lookup(identifier,session)

@app.post('/api/v1/models/verify-requests', response_model=agent_model_verify.Receipt)
def agent_model_verify_request(data:agent_model_verify.RequestInput,request:Request,session:Session=Depends(session_for_request)):
    _authorized(request,'models_verify');return agent_model_verify.submit(data,session)


def music_start_read_permission(request:Request):
    _authorized(request,'music_start_read')
def music_start_permission(request:Request):
    _authorized(request,'music_start')

@app.get('/api/v1/music-start/context/{job_id}',response_model=agent_music_start.Context,dependencies=[Depends(music_start_read_permission)])
def agent_music_start_context(job_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN'));return agent_music_start.context(job_id,session)

@app.get('/api/v1/music-start/policy',dependencies=[Depends(music_start_read_permission)])
def agent_music_start_policy(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_music_start.policy(session)

@app.get('/api/v1/music-start/requests/{identifier}',response_model=agent_music_start.Receipt,dependencies=[Depends(music_start_read_permission)])
def agent_music_start_lookup(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_music_start.lookup(identifier,session)

@app.post('/api/v1/music-start/requests',response_model=agent_music_start.Receipt,dependencies=[Depends(music_start_permission)])
def agent_music_start_request(data:agent_music_start.Proposal,session:Session=Depends(session_for_request)):
    return agent_music_start.submit(data,session)

@app.post('/api/v1/music-start/requests/{identifier}/execute',response_model=agent_music_start.Receipt,dependencies=[Depends(music_start_permission)])
def agent_music_start_execute(identifier:str,session:Session=Depends(session_for_request)):
    return agent_music_start.execute(identifier,session)


def visual_assets_read_permission(request:Request):
    _authorized(request,'visual_assets_read')
def visual_assets_bytes_permission(request:Request):
    _authorized(request,'visual_assets_bytes')

def visual_import_read_permission(request: Request):
    _authorized(request, 'visual_import_read')

def visual_import_write_permission(request: Request):
    _authorized(request, 'visual_import_write')

def visual_delete_read_permission(request: Request):
    _authorized(request, 'visual_delete_read')

def visual_delete_write_permission(request: Request):
    _authorized(request, 'visual_delete_write')

@app.get('/api/v1/visual-deletes/policy', dependencies=[Depends(visual_delete_read_permission)])
def agent_visual_delete_policy(session: Session = Depends(session_for_request)):
    return agent_visual_delete.policy(session)

@app.get('/api/v1/visual-deletes/{identifier}', response_model=agent_visual_delete.Receipt, dependencies=[Depends(visual_delete_read_permission)])
def agent_visual_delete_get(identifier: str, session: Session = Depends(session_for_request)):
    return agent_visual_delete.read(session, identifier)

@app.post('/api/v1/visual-deletes', response_model=agent_visual_delete.Receipt, dependencies=[Depends(visual_delete_write_permission)])
def agent_visual_delete_submit(data: agent_visual_delete.Proposal, session: Session = Depends(session_for_request)):
    return agent_visual_delete.submit(data, session)

@app.get('/api/v1/visual-imports', response_model=agent_visual_import.OpenImports, dependencies=[Depends(visual_import_read_permission)])
def agent_visual_import_list(session: Session = Depends(session_for_request)):
    return agent_visual_import.list_open(session)

@app.get('/api/v1/visual-imports/{identifier}', response_model=agent_visual_import.Receipt, dependencies=[Depends(visual_import_read_permission)])
def agent_visual_import_get(identifier: str, session: Session = Depends(session_for_request)):
    return agent_visual_import.get(session, identifier)

@app.post('/api/v1/visual-imports', response_model=agent_visual_import.Receipt, dependencies=[Depends(visual_import_write_permission)])
def agent_visual_import_begin(data: agent_visual_import.Proposal, session: Session = Depends(session_for_request)):
    return agent_visual_import.begin(session, data)

@app.put('/api/v1/visual-imports/{identifier}/part', response_model=agent_visual_import.Receipt, dependencies=[Depends(visual_import_write_permission)])
def agent_visual_import_part(identifier: str, data: agent_visual_import.Part, session: Session = Depends(session_for_request)):
    return agent_visual_import.put_part(session, identifier, data)

@app.post('/api/v1/visual-imports/{identifier}/complete', response_model=agent_visual_import.Receipt, dependencies=[Depends(visual_import_write_permission)])
def agent_visual_import_complete(identifier: str, session: Session = Depends(session_for_request)):
    return agent_visual_import.complete(session, identifier)

@app.post('/api/v1/visual-imports/{identifier}/cancel', response_model=agent_visual_import.Receipt, dependencies=[Depends(visual_import_write_permission)])
def agent_visual_import_cancel(identifier: str, session: Session = Depends(session_for_request)):
    return agent_visual_import.cancel(session, identifier)

def vst3_settings_read_permission(request: Request):
    _authorized(request, 'vst3_settings_read')

def vst3_settings_create_permission(request: Request):
    _authorized(request, 'vst3_settings_create')

def vst3_settings_delete_permission(request: Request):
    _authorized(request, 'vst3_settings_delete')

def vst3_scan_read_permission(request: Request):
    _authorized(request, 'vst3_scan_read')

def vst3_scan_inspect_permission(request: Request):
    _authorized(request, 'vst3_scan_inspect')

def vst3_scan_execute_permission(request: Request):
    _authorized(request, 'vst3_scan_execute')

def vst3_render_read_permission(request: Request):
    _authorized(request, 'vst3_render_read')

def vst3_render_execute_permission(request: Request):
    _authorized(request, 'vst3_render_execute')

def vst3_recovery_read_permission(request: Request):
    _authorized(request, 'vst3_recovery_read')

def vst3_recover_permission(request: Request):
    _authorized(request, 'vst3_recover')

def vst3_discard_permission(request: Request):
    _authorized(request, 'vst3_discard')

def vst3_preview_read_permission(request: Request):
    _authorized(request, 'vst3_preview_read')

def vst3_preview_execute_permission(request: Request):
    _authorized(request, 'vst3_preview_execute')

def vst3_preview_audio_permission(request: Request):
    _authorized(request, 'vst3_preview_audio')

def vst3_preview_cleanup_permission(request: Request):
    _authorized(request, 'vst3_preview_cleanup')

@app.get('/api/v1/vst3-preview/policy', dependencies=[Depends(vst3_preview_read_permission)])
def agent_vst3_preview_policy(session: Session = Depends(session_for_request)):
    return agent_vst3_preview.policy(session)

@app.get('/api/v1/vst3-preview/cleanup-pending', response_model=agent_vst3_preview.CleanupPage, dependencies=[Depends(vst3_preview_read_permission)])
def agent_vst3_preview_cleanup_pending(session: Session = Depends(session_for_request)):
    return agent_vst3_preview.list_cleanup(session)

@app.get('/api/v1/vst3-preview/requests/{identifier}', response_model=agent_vst3_preview.Receipt, dependencies=[Depends(vst3_preview_read_permission)])
def agent_vst3_preview_get(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_preview.lookup(identifier,session)

@app.post('/api/v1/vst3-preview/requests', response_model=agent_vst3_preview.Receipt, dependencies=[Depends(vst3_preview_execute_permission)])
def agent_vst3_preview_submit(data: agent_vst3_preview.Proposal, session: Session = Depends(session_for_request)):
    return agent_vst3_preview.submit(data,session)

@app.post('/api/v1/vst3-preview/requests/{identifier}/execute', response_model=agent_vst3_preview.Receipt, dependencies=[Depends(vst3_preview_execute_permission)])
def agent_vst3_preview_execute(identifier: str, request: Request, session: Session = Depends(session_for_request)):
    return agent_vst3_preview.execute(identifier,request,session)

@app.get('/api/v1/vst3-preview/requests/{identifier}/chunk', response_model=agent_vst3_preview.Chunk, dependencies=[Depends(vst3_preview_audio_permission)])
def agent_vst3_preview_chunk(identifier: str, offset: int = Query(default=0,ge=0,lt=agent_vst3_preview.MAX_AUDIO), length: int = Query(default=65536,ge=1,le=agent_vst3_preview.CHUNK), expected_sha256: str | None = Query(default=None,pattern=r'^[0-9a-f]{64}$'), session: Session = Depends(session_for_request)):
    return agent_vst3_preview.read_chunk(identifier,offset,length,expected_sha256,session)

@app.post('/api/v1/vst3-preview/requests/{identifier}/cleanup', response_model=agent_vst3_preview.Receipt, dependencies=[Depends(vst3_preview_cleanup_permission)])
def agent_vst3_preview_cleanup(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_preview.cleanup(identifier,session)

@app.get('/api/v1/vst3-recovery/publications', response_model=agent_vst3_recovery.PendingPage, dependencies=[Depends(vst3_recovery_read_permission)])
def agent_vst3_recovery_publications(request: Request, response: Response, offset: int = Query(default=0,ge=0,le=1000000), session: Session = Depends(session_for_request)):
    from newsrs import vst3_api
    return vst3_api.recovery_list(request,response,offset,session)

@app.get('/api/v1/vst3-recovery/contexts/{identifier}', response_model=agent_vst3_recovery.Context, dependencies=[Depends(vst3_recovery_read_permission)])
def agent_vst3_recovery_context(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_recovery.context(identifier,session)

@app.get('/api/v1/vst3-recovery/policy/{action}', dependencies=[Depends(vst3_recovery_read_permission)])
def agent_vst3_recovery_policy(action: agent_vst3_recovery.Action, session: Session = Depends(session_for_request)):
    return agent_vst3_recovery.policy(action,session)

@app.get('/api/v1/vst3-recovery/requests/{identifier}', response_model=agent_vst3_recovery.Receipt, dependencies=[Depends(vst3_recovery_read_permission)])
def agent_vst3_recovery_get(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_recovery.lookup(identifier,session)

@app.post('/api/v1/vst3-recovery/recover', response_model=agent_vst3_recovery.Receipt, dependencies=[Depends(vst3_recover_permission)])
def agent_vst3_recovery_request_recover(data: agent_vst3_recovery.Proposal, session: Session = Depends(session_for_request)):
    if data.action!='recover':raise HTTPException(422,'Neplatný druh žádosti.')
    return agent_vst3_recovery.submit(data,session)

@app.post('/api/v1/vst3-recovery/discard', response_model=agent_vst3_recovery.Receipt, dependencies=[Depends(vst3_discard_permission)])
def agent_vst3_recovery_request_discard(data: agent_vst3_recovery.Proposal, session: Session = Depends(session_for_request)):
    if data.action!='discard':raise HTTPException(422,'Neplatný druh žádosti.')
    return agent_vst3_recovery.submit(data,session)

@app.post('/api/v1/vst3-recovery/recover/{identifier}/execute', response_model=agent_vst3_recovery.Receipt, dependencies=[Depends(vst3_recover_permission)])
def agent_vst3_recovery_execute_recover(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_recovery.execute(identifier,session,'recover')

@app.post('/api/v1/vst3-recovery/discard/{identifier}/execute', response_model=agent_vst3_recovery.Receipt, dependencies=[Depends(vst3_discard_permission)])
def agent_vst3_recovery_execute_discard(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_recovery.execute(identifier,session,'discard')

@app.get('/api/v1/vst3-render/policy', dependencies=[Depends(vst3_render_read_permission)])
def agent_vst3_render_policy(session: Session = Depends(session_for_request)):
    return agent_vst3_render.policy(session)

@app.get('/api/v1/vst3-render/requests/{identifier}', response_model=agent_vst3_render.Receipt, dependencies=[Depends(vst3_render_read_permission)])
def agent_vst3_render_get(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_render.lookup(identifier, session)

@app.post('/api/v1/vst3-render/requests', response_model=agent_vst3_render.Receipt, dependencies=[Depends(vst3_render_execute_permission)])
def agent_vst3_render_submit(data: agent_vst3_render.Proposal, session: Session = Depends(session_for_request)):
    return agent_vst3_render.submit(data, session)

@app.post('/api/v1/vst3-render/requests/{identifier}/execute', response_model=agent_vst3_render.Receipt, dependencies=[Depends(vst3_render_execute_permission)])
def agent_vst3_render_execute(identifier: str, request: Request, session: Session = Depends(session_for_request)):
    return agent_vst3_render.execute(identifier, request, session)

@app.get('/api/v1/vst3-scan/policy', dependencies=[Depends(vst3_scan_read_permission)])
def agent_vst3_scan_policy(session: Session = Depends(session_for_request)):
    return agent_vst3_scan.policy(session)

@app.get('/api/v1/vst3-scan/requests/{identifier}', response_model=agent_vst3_scan.Receipt, dependencies=[Depends(vst3_scan_read_permission)])
def agent_vst3_scan_get(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_scan.lookup(identifier, session)

@app.post('/api/v1/vst3-scan/inspect', response_model=agent_vst3_scan.Inspection, dependencies=[Depends(vst3_scan_inspect_permission)])
def agent_vst3_scan_inspect(data: agent_vst3_scan.Paths):
    return agent_vst3_scan.inspect(data)

@app.post('/api/v1/vst3-scan/requests', response_model=agent_vst3_scan.Receipt, dependencies=[Depends(vst3_scan_execute_permission)])
def agent_vst3_scan_submit(data: agent_vst3_scan.Proposal, session: Session = Depends(session_for_request)):
    return agent_vst3_scan.submit(data, session)

@app.post('/api/v1/vst3-scan/requests/{identifier}/execute', response_model=agent_vst3_scan.Receipt, dependencies=[Depends(vst3_scan_execute_permission)])
def agent_vst3_scan_execute(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_scan.execute(identifier, session)

@app.get('/api/v1/vst3-settings/{identifier}', response_model=agent_vst3_settings.SettingContext, dependencies=[Depends(vst3_settings_read_permission)])
def agent_vst3_setting_context(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_settings.context(session, identifier)

@app.get('/api/v1/vst3-setting-requests/{identifier}', response_model=agent_vst3_settings.Receipt, dependencies=[Depends(vst3_settings_read_permission)])
def agent_vst3_setting_request(identifier: str, session: Session = Depends(session_for_request)):
    return agent_vst3_settings.get(session, identifier)

@app.post('/api/v1/vst3-setting-requests/create', response_model=agent_vst3_settings.Receipt, dependencies=[Depends(vst3_settings_create_permission)])
def agent_vst3_setting_create(data: agent_vst3_settings.Create, session: Session = Depends(session_for_request)):
    return agent_vst3_settings.create(session, data)

@app.post('/api/v1/vst3-setting-requests/delete', response_model=agent_vst3_settings.Receipt, dependencies=[Depends(vst3_settings_delete_permission)])
def agent_vst3_setting_delete(data: agent_vst3_settings.Delete, session: Session = Depends(session_for_request)):
    return agent_vst3_settings.delete(session, data)

@app.get('/api/v1/vst3-settings', dependencies=[Depends(vst3_settings_read_permission)])
def agent_vst3_settings_list(snapshot_signature: str = Query(pattern=r'^[a-f0-9]{64}$'),
                        class_id: str = Query(pattern=r'^[A-F0-9]{32}$'),
                        session: Session = Depends(session_for_request)):
    from newsrs.models import Vst3ParameterSetting
    from newsrs.vst3_settings import _view
    from newsrs.vst3_settings_schema import MAX_PER_EFFECT
    rows = session.scalars(select(Vst3ParameterSetting).where(
        Vst3ParameterSetting.snapshot_signature == snapshot_signature,
        Vst3ParameterSetting.class_id == class_id).order_by(
        Vst3ParameterSetting.name_key, Vst3ParameterSetting.id).limit(MAX_PER_EFFECT + 1)).all()
    if len(rows) > MAX_PER_EFFECT:
        raise HTTPException(409, 'Příliš mnoho nastavení vyžaduje kontrolu.')
    return {'items': [_view(row) for row in rows]}

@app.get('/api/v1/visual-assets',response_model=agent_visual_assets.Page,dependencies=[Depends(visual_assets_read_permission)])
def agent_visual_assets_list(limit:int=Query(default=10,ge=1,le=25),before_time:str|None=Query(default=None,min_length=1,max_length=40),before_id:str|None=Query(default=None,min_length=36,max_length=36),session:Session=Depends(session_for_request)):
    from pydantic import ValidationError
    if (before_time is None)!=(before_id is None):raise HTTPException(422,'Neúplná pozice ve výpisu.')
    try:cursor=agent_visual_assets.Cursor(created_at=before_time,id=before_id) if before_time is not None else None
    except ValidationError:raise HTTPException(422,'Neplatná pozice ve výpisu.') from None
    return agent_visual_assets.listing(session,limit,cursor)

@app.get('/api/v1/visual-assets/capabilities',response_model=agent_visual_assets.Capabilities,dependencies=[Depends(visual_assets_read_permission)])
def agent_visual_asset_capabilities(response:Response):
    response.headers['Cache-Control']='private, no-store'
    visual=agent_visual_assets.visual_media
    return visual.visual_capabilities(visual._windows_media_enabled())

@app.get('/api/v1/visual-assets/{identifier}',response_model=agent_visual_assets.Asset,dependencies=[Depends(visual_assets_read_permission)])
def agent_visual_asset(identifier:str,session:Session=Depends(session_for_request)):
    return agent_visual_assets.detail(session,identifier)

@app.get('/api/v1/visual-assets/{identifier}/chunk',response_model=agent_visual_assets.Chunk,dependencies=[Depends(visual_assets_bytes_permission)])
def agent_visual_asset_chunk(identifier:str,offset:int=Query(default=0,ge=0,lt=agent_visual_assets.MAX_BYTES),length:int=Query(default=65536,ge=1,le=agent_visual_assets.CHUNK),expected_sha256:str|None=Query(default=None,pattern=r'^[0-9a-f]{64}$'),session:Session=Depends(session_for_request)):
    return agent_visual_assets.read_chunk(session,identifier,offset,length,expected_sha256)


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
