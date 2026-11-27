"""Local-only application entry point for the first development slice."""
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from newsrs.feeds import router as feeds_router
from newsrs.refresh import router as refresh_router
from newsrs.selection_rules import router as selection_rules_router
from newsrs.feed_conflicts import router as feed_conflicts_router
from newsrs.articles import router as articles_router
from newsrs.workflow_status import router as workflow_status_router
from newsrs.opml_api import router as opml_router
from newsrs.feed_scheduler import start_scheduler
from newsrs.prompts import router as prompts_router
from newsrs.music_styles import router as music_styles_router
from newsrs.song_wizard import router as song_wizard_router, start_worker as start_song_wizard
from newsrs.creation_sets import router as creation_sets_router
from newsrs.creation_set_export import router as creation_set_export_router
from newsrs.creation_set_import import router as creation_set_import_router
from newsrs.agent_review import router as agent_review_router
from newsrs.agent_article_review import router as agent_article_review_router
from newsrs.agent_lyric_review import router as agent_lyric_review_router
from newsrs.agent_obs_video_review import router as agent_obs_video_review_router
from newsrs.agent_stream_control import router as agent_stream_control_router
from newsrs.agent_scene_control import router as agent_scene_control_router
from newsrs.agent_obs_vst_control import router as agent_obs_vst_control_router
from newsrs.agent_obs_scene_create_review import router as agent_obs_scene_create_review_router
from newsrs.agent_scene_library import router as agent_scene_library_router
from newsrs.agent_pending_summary import router as agent_pending_summary_router
from newsrs.agent_obs_sync import router as agent_obs_sync_router
from newsrs.agent_playlist_changes import router as agent_playlist_changes_router
from newsrs.agent_playlist_rules import router as agent_playlist_rules_router
from newsrs.agent_feed_update import router as agent_feed_update_router
from newsrs.agent_feed_rule import router as agent_feed_rule_router
from newsrs.agent_feed_refresh import router as agent_feed_refresh_router
from newsrs.agent_feed_delete import router as agent_feed_delete_router
from newsrs.agent_visual_delete import router as agent_visual_delete_router
from newsrs.agent_vst3_scan import router as agent_vst3_scan_router
from newsrs.agent_vst3_render import router as agent_vst3_render_router
from newsrs.agent_vst3_recovery import router as agent_vst3_recovery_router
from newsrs.agent_vst3_preview import router as agent_vst3_preview_router
from newsrs.agent_opml import router as agent_opml_router
from newsrs.agent_feed_conflict import router as agent_feed_conflict_router
from newsrs.agent_local_control import router as agent_local_control_router
from newsrs.agent_hls_control import router as agent_hls_control_router
from newsrs.agent_visual_control_api import router as agent_visual_control_router
from newsrs.agent_model_removal_api import router as agent_model_removal_router
from newsrs.agent_sessions_api import router as agent_sessions_router
from newsrs.agent_provider_changes_api import router as agent_provider_changes_router
from newsrs.agent_manual_transfer_cancel_api import router as agent_manual_transfer_cancel_router
from newsrs.agent_model_partial_discard_api import router as agent_model_partial_discard_router
from newsrs.agent_engine_import_api import router as agent_engine_import_router
from newsrs.agent_vst3_inventory import router as agent_vst3_inventory_router
from newsrs.agent_vst3_snapshot_context import router as agent_vst3_snapshot_context_router
from newsrs.agent_vst3_snapshot_delete_api import router as agent_vst3_snapshot_delete_router
from newsrs.agent_backup_cleanup_api import router as agent_backup_cleanup_router
from newsrs.agent_work_link_cleanup_api import router as agent_work_link_cleanup_router
from newsrs.agent_backup_upload_local import router as agent_backup_upload_local_router
from newsrs.agent_vst3_live_check_api import router as agent_vst3_live_check_router
from newsrs.agent_model_selection import router as agent_model_selection_router
from newsrs.agent_music_start import router as agent_music_start_router
from newsrs.agent_acestep_local import router as agent_acestep_local_router
from newsrs.agent_dataset_local import router as agent_dataset_local_router
from newsrs.agent_plugin_local import router as agent_plugin_local_router
from newsrs.agent_model_license import router as agent_model_license_router
from newsrs.agent_model_transfer_local import router as agent_model_transfer_local_router
from newsrs.agent_provider_status import router as agent_provider_status_router
from newsrs.agent_local_start import router as agent_local_start_router
from newsrs.lyrics import router as lyrics_router
from newsrs.prompt_transfer import router as prompt_transfer_router
from newsrs.lyric_generation import router as lyric_generation_router
from newsrs.music_api import router as music_router
from newsrs.orphan_results import router as orphan_results_router
from newsrs.music_recovery import start_recovery
from newsrs.model_downloads import manager as model_download_manager
from newsrs.models_api import router as models_router
from newsrs.tracks import router as tracks_router
from newsrs.playlist import router as playlist_router
from newsrs.playback_lease import router as playback_lease_router
from newsrs.backup_api import router as backup_router
from newsrs.provider_credentials import router as provider_credentials_router
from newsrs.stream_profiles import router as stream_profiles_router
from newsrs.obs_status import router as obs_status_router
from newsrs.linux_audio_output import router as linux_audio_output_router
from newsrs.linux_audio_monitor import router as linux_audio_monitor_router
from newsrs.playlist_preview import router as playlist_preview_router
from newsrs.linux_playlist_output import router as linux_playlist_output_router
from newsrs.obs_scene import router as obs_scene_router
from newsrs.obs_hls_runtime import router as obs_hls_runtime_router, manager as hls_runtime_manager
from newsrs.obs_visual_runtime import router as obs_visual_runtime_router, manager as visual_runtime_manager
from newsrs.obs_video_apply import router as obs_video_apply_router
from newsrs.obs_output_inspect import router as obs_output_inspect_router
from newsrs.obs_vst import router as obs_vst_router
from newsrs.vst3_api import router as vst3_router
from newsrs.obs_stream_control import router as obs_stream_control_router
from newsrs.obs_scene_control import router as obs_scene_control_router
from newsrs.obs_playlist_sync import router as obs_playlist_sync_router
from newsrs.system_metrics import router as system_metrics_router
from newsrs.system_history import router as system_history_router, start_history
from newsrs.vst3_settings import router as vst3_settings_router
from newsrs.visual_media import router as visual_media_router
from newsrs.alerts import router as alerts_router
from newsrs.alert_history import router as alert_history_router, start_alert_monitor
from newsrs.obs_alert_history import router as obs_alert_history_router, start_obs_alert_monitor
from newsrs.obs_metrics import router as obs_metrics_router
from newsrs.live_alert_history import router as live_alert_history_router, start_live_alert_monitor
from newsrs.plugin_registry import router as plugin_registry_router
from newsrs.activity import router as activity_router
from newsrs.access_events import router as access_events_router


@asynccontextmanager
async def lifespan(_app):
    stop, thread = start_scheduler()
    history_stop, history_thread = start_history()
    music_stop, music_thread = start_recovery()
    alert_stop, alert_thread = start_alert_monitor()
    obs_alert_stop, obs_alert_thread = start_obs_alert_monitor()
    live_alert_stop, live_alert_thread = start_live_alert_monitor()
    wizard_stop, wizard_thread = start_song_wizard()
    try:
        yield
    finally:
        stop.set()
        history_stop.set()
        music_stop.set()
        alert_stop.set()
        obs_alert_stop.set()
        live_alert_stop.set()
        wizard_stop.set()
        await asyncio.to_thread(hls_runtime_manager.close)
        await asyncio.to_thread(visual_runtime_manager.close)
        await asyncio.to_thread(model_download_manager.close)
        await asyncio.to_thread(thread.join, 20)
        await asyncio.to_thread(history_thread.join, 10)
        await asyncio.to_thread(music_thread.join, 10)
        await asyncio.to_thread(alert_thread.join, 10)
        await asyncio.to_thread(obs_alert_thread.join, 15)
        await asyncio.to_thread(live_alert_thread.join, 10)
        await asyncio.to_thread(wizard_thread.join, 130)


app = FastAPI(title="NewsRS", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "newsrs.localhost", "[::1]", "testserver"])
app.include_router(feeds_router)
app.include_router(selection_rules_router)
app.include_router(refresh_router)
app.include_router(feed_conflicts_router)
app.include_router(articles_router)
app.include_router(workflow_status_router)
app.include_router(opml_router)
app.include_router(prompts_router)
app.include_router(music_styles_router)
app.include_router(creation_sets_router)
app.include_router(song_wizard_router)
app.include_router(creation_set_export_router)
app.include_router(creation_set_import_router)
app.include_router(agent_review_router)
app.include_router(agent_article_review_router)
app.include_router(agent_lyric_review_router)
app.include_router(agent_obs_video_review_router)
app.include_router(agent_stream_control_router)
app.include_router(agent_scene_control_router)
app.include_router(agent_obs_vst_control_router)
app.include_router(agent_obs_scene_create_review_router)
app.include_router(agent_scene_library_router)
app.include_router(agent_pending_summary_router)
app.include_router(agent_obs_sync_router)
app.include_router(agent_playlist_changes_router)
app.include_router(agent_playlist_rules_router)
app.include_router(agent_feed_update_router)
app.include_router(agent_feed_rule_router)
app.include_router(agent_feed_refresh_router)
app.include_router(agent_feed_delete_router)
app.include_router(agent_visual_delete_router)
app.include_router(agent_vst3_scan_router)
app.include_router(agent_vst3_render_router)
app.include_router(agent_vst3_recovery_router)
app.include_router(agent_vst3_preview_router)
app.include_router(agent_opml_router)
app.include_router(agent_feed_conflict_router)
app.include_router(agent_local_control_router)
app.include_router(agent_hls_control_router)
app.include_router(agent_visual_control_router)
app.include_router(agent_model_removal_router)
app.include_router(agent_sessions_router)
app.include_router(agent_provider_changes_router)
app.include_router(agent_manual_transfer_cancel_router)
app.include_router(agent_model_partial_discard_router)
app.include_router(agent_engine_import_router)
app.include_router(agent_vst3_inventory_router)
app.include_router(agent_vst3_snapshot_context_router)
app.include_router(agent_vst3_snapshot_delete_router)
app.include_router(agent_backup_cleanup_router)
app.include_router(agent_work_link_cleanup_router)
app.include_router(agent_vst3_live_check_router)
app.include_router(agent_model_selection_router)
app.include_router(agent_music_start_router)
app.include_router(agent_acestep_local_router)
app.include_router(agent_dataset_local_router)
app.include_router(agent_plugin_local_router)
app.include_router(agent_model_license_router)
app.include_router(agent_model_transfer_local_router)
app.include_router(agent_provider_status_router)
app.include_router(agent_local_start_router)
app.include_router(prompt_transfer_router)
app.include_router(lyric_generation_router)
app.include_router(music_router)
app.include_router(orphan_results_router)
app.include_router(models_router)
app.include_router(tracks_router)
app.include_router(playlist_router)
app.include_router(playback_lease_router)
app.include_router(agent_backup_upload_local_router)
app.include_router(backup_router)
app.include_router(provider_credentials_router)
app.include_router(stream_profiles_router)
app.include_router(obs_status_router)
app.include_router(linux_audio_output_router)
app.include_router(linux_audio_monitor_router)
app.include_router(linux_playlist_output_router)
app.include_router(playlist_preview_router)
app.include_router(obs_video_apply_router)
app.include_router(obs_output_inspect_router)
app.include_router(obs_vst_router)
app.include_router(vst3_router)
app.include_router(obs_stream_control_router)
app.include_router(obs_scene_control_router)
app.include_router(obs_scene_router)
app.include_router(obs_hls_runtime_router)
app.include_router(obs_visual_runtime_router)
app.include_router(obs_playlist_sync_router)
app.include_router(system_metrics_router)
app.include_router(system_history_router)
app.include_router(vst3_settings_router)
app.include_router(visual_media_router)
app.include_router(alerts_router)
app.include_router(alert_history_router)
app.include_router(obs_alert_history_router)
app.include_router(obs_metrics_router)
app.include_router(live_alert_history_router)
app.include_router(plugin_registry_router)
app.include_router(activity_router)
app.include_router(access_events_router)
app.include_router(lyrics_router)


@app.exception_handler(RequestValidationError)
async def hide_invalid_input(_request, _exc):
    # Validation errors must not echo submitted URLs, tokens or OPML contents.
    return JSONResponse(status_code=422, content={"detail": "Zkontrolujte prosím zadané údaje."})


@app.middleware("http")
async def protect_browser_mutations(request, call_next):
    # The development UI is local; do not allow a different website to mutate it.
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        desktop_origin = getattr(request.app.state, 'desktop_origin', None)
        access_origin = getattr(request.app.state, 'access_origin', None)
        allowed = ({access_origin} if access_origin else {desktop_origin} if desktop_origin else
                   {"http://127.0.0.1:5173", "http://localhost:5173",
                    "http://127.0.0.1:18765", "http://localhost:18765"})
        if origin is not None and origin not in allowed:
            return JSONResponse(status_code=403, content={"detail": "Nepovolený původ požadavku"})
    access_control = getattr(request.app.state, 'access_control', None)
    if access_control is not None:
        from newsrs.local_access import handle_access
        response = await handle_access(request, access_control)
        if response is not None:
            return response
    elif request.url.path == '/auth/status' and request.method == 'GET':
        return JSONResponse({'enabled':False}, headers={'Cache-Control':'no-store'})
    response = await call_next(request)
    if access_control is not None:
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
    return response


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "newsrs-backend"}
