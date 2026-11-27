"""Private, verified SQLite and music backups with isolated, no-overwrite restore.

The archive is unencrypted and deliberately excludes keyrings, models, runtimes,
work directories and unrelated files. Complete backup and restore flows remain Linux-only.
"""
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
from hashlib import sha256
import argparse
import ctypes
import errno
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
from uuid import UUID, uuid4
import zipfile

from newsrs.backup import backup_database
from newsrs.db import default_database_path
from newsrs.stream_schema import STATEMENTS as STREAM_SCHEMA
from newsrs.visual_schema import STATEMENTS as VISUAL_SCHEMA
from newsrs.playback_schema import STATEMENTS as PLAYBACK_SCHEMA
from newsrs.playback_report_schema import STATEMENTS as PLAYBACK_REPORT_SCHEMA
from newsrs.visual_transition_schema import STATEMENTS as VISUAL_TRANSITION_SCHEMA
from newsrs.lyric_sources_schema import STATEMENTS as LYRIC_SOURCES_SCHEMA
from newsrs.plugin_generation_schema import STATEMENTS as PLUGIN_GENERATION_SCHEMA
from newsrs.visual_overlay_schema import STATEMENTS as VISUAL_OVERLAY_SCHEMA
from newsrs.feed_conflict_schema import STATEMENT as FEED_CONFLICT_SCHEMA
from newsrs.feed_conflict_record_schema import STATEMENTS as FEED_CONFLICT_RECORD_SCHEMA
from newsrs.job_retry_schema import STATEMENTS as JOB_RETRY_SCHEMA
from newsrs.feed_conflict_assignment_schema import STATEMENTS as FEED_ASSIGNMENT_SCHEMA
from newsrs.feed_conflict_assignment_schema import assignment_guard, creation_guard
from newsrs.playlist_rules_schema import STATEMENT as PLAYLIST_RULES_SCHEMA
from newsrs.playback_history_schema import STATEMENTS as PLAYBACK_HISTORY_SCHEMA
from newsrs.playlist_autofill_schema import STATEMENTS as PLAYLIST_AUTOFILL_SCHEMA
from newsrs.vst3_derivation_schema import STATEMENT as VST3_DERIVATION_SCHEMA
from newsrs.vst3_publication_schema import STATEMENT as VST3_PUBLICATION_SCHEMA
from newsrs.visual_text_layer_schema import STATEMENTS as VISUAL_TEXT_LAYER_SCHEMA
from newsrs.vst3_parameter_schema import STATEMENTS as VST3_PARAMETER_SCHEMA
from newsrs.vst3_tail_schema import STATEMENTS as VST3_TAIL_SCHEMA
from newsrs.vst3_parameters import decode_parameters
from newsrs.vst3_settings_schema import STATEMENTS as VST3_SETTINGS_SCHEMA, MAX_SETTINGS, MAX_PER_EFFECT, clean_name
from newsrs.selection_rule_schema import STATEMENTS as SELECTION_SCHEMA, decode_terms
from newsrs.agent_article_schema import STATEMENTS as AGENT_ARTICLE_SCHEMA
from newsrs.agent_playlist_schema import STATEMENTS as AGENT_PLAYLIST_SCHEMA
from newsrs.access_event_schema import STATEMENTS as ACCESS_EVENT_SCHEMA
from newsrs.alert_threshold_schema import STATEMENT as ALERT_THRESHOLD_SCHEMA
from newsrs.yue_duration_schema import STATEMENT as YUE_DURATION_SCHEMA
from newsrs.alert_history_schema import STATEMENTS as ALERT_HISTORY_SCHEMA
from newsrs.agent_lyric_schema import STATEMENTS as AGENT_LYRIC_SCHEMA
from newsrs.agent_job_schema import STATEMENTS as AGENT_JOB_SCHEMA
from newsrs.agent_track_schema import STATEMENTS as AGENT_TRACK_SCHEMA
from newsrs.obs_alert_history_schema import STATEMENTS as OBS_ALERT_SCHEMA
from newsrs.agent_scene_schema import STATEMENTS as AGENT_SCENE_SCHEMA
from newsrs.live_alert_history_schema import STATEMENTS as LIVE_ALERT_SCHEMA
from newsrs.music_style_schema import STATEMENTS as MUSIC_STYLE_SCHEMA
from newsrs.obs_metrics_schema import STATEMENTS as OBS_METRICS_SCHEMA
from newsrs.creation_set_schema import STATEMENTS as CREATION_SET_SCHEMA, rebuild_duration_constraint
from newsrs.agent_review_schema import STATEMENTS as AGENT_REVIEW_SCHEMA
from newsrs.agent_playlist_rules_schema import STATEMENTS as AGENT_PLAYLIST_RULE_SCHEMA
from newsrs.agent_prompt_metadata_schema import STATEMENTS as AGENT_PROMPT_METADATA_SCHEMA
from newsrs.agent_article_review_schema import STATEMENTS as AGENT_ARTICLE_REVIEW_SCHEMA
from newsrs.agent_playlist_changes_schema import STATEMENTS as AGENT_PLAYLIST_CHANGES_SCHEMA
from newsrs.agent_lyric_review_schema import STATEMENTS as AGENT_LYRIC_REVIEW_SCHEMA
from newsrs.agent_obs_video_review_schema import STATEMENTS as AGENT_OBS_VIDEO_REVIEW_SCHEMA
from newsrs.agent_stream_control_schema import STATEMENTS as AGENT_STREAM_CONTROL_SCHEMA
from newsrs.agent_scene_control_schema import STATEMENTS as AGENT_SCENE_CONTROL_SCHEMA
from newsrs.agent_obs_sync_schema import STATEMENTS as AGENT_OBS_SYNC_SCHEMA
from newsrs.agent_alert_settings_schema import STATEMENTS as AGENT_ALERT_SETTINGS_SCHEMA
from newsrs.agent_feed_create_schema import STATEMENTS as AGENT_FEED_CREATE_SCHEMA
from newsrs.agent_feed_update_schema import STATEMENTS as AGENT_FEED_UPDATE_SCHEMA
from newsrs.agent_feed_rule_schema import STATEMENTS as AGENT_FEED_RULE_SCHEMA
from newsrs.agent_prompt_transfer_schema import STATEMENTS as AGENT_PROMPT_TRANSFER_SCHEMA
from newsrs.gpu_metric_schema import STATEMENTS as GPU_METRIC_SCHEMA
from newsrs.agent_feed_refresh_schema import STATEMENTS as AGENT_FEED_REFRESH_SCHEMA
from newsrs.agent_feed_delete_schema import STATEMENTS as AGENT_FEED_DELETE_SCHEMA
from newsrs.agent_opml_schema import STATEMENTS as AGENT_OPML_SCHEMA
from newsrs.agent_feed_conflict_schema import STATEMENTS as AGENT_FEED_CONFLICT_SCHEMA
from newsrs.local_player_report_schema import STATEMENTS as LOCAL_PLAYER_REPORT_SCHEMA
from newsrs.agent_local_control_schema import STATEMENTS as AGENT_LOCAL_CONTROL_SCHEMA
from newsrs.agent_local_start_schema import STATEMENTS as AGENT_LOCAL_START_SCHEMA
from newsrs.agent_hls_control_schema import STATEMENTS as AGENT_HLS_CONTROL_SCHEMA
from newsrs.agent_model_selection_schema import STATEMENTS as AGENT_MODEL_SELECTION_SCHEMA
from newsrs.agent_model_verify_schema import STATEMENTS as AGENT_MODEL_VERIFY_SCHEMA
from newsrs.agent_music_start_schema import STATEMENTS as AGENT_MUSIC_START_SCHEMA
from newsrs.vst3_chain import MAX_EFFECTS

from newsrs.agent_visual_import_schema import STATEMENTS as AGENT_VISUAL_IMPORT_SCHEMA

from newsrs.agent_visual_delete_schema import STATEMENTS as AGENT_VISUAL_DELETE_SCHEMA

from newsrs.agent_vst3_settings_schema import STATEMENTS as AGENT_VST3_SETTINGS_SCHEMA

from newsrs.agent_vst3_scan_schema import STATEMENTS as AGENT_VST3_SCAN_SCHEMA

from newsrs.agent_vst3_render_schema import STATEMENTS as AGENT_VST3_RENDER_SCHEMA

from newsrs.agent_vst3_recovery_schema import STATEMENTS as AGENT_VST3_RECOVERY_SCHEMA

from newsrs.agent_vst3_preview_schema import STATEMENTS as AGENT_VST3_PREVIEW_SCHEMA
from newsrs.agent_backup_create_schema import STATEMENTS as AGENT_BACKUP_CREATE_SCHEMA
from newsrs.agent_backup_verify_schema import STATEMENTS as AGENT_BACKUP_VERIFY_SCHEMA
from newsrs.agent_backup_restore_schema import STATEMENTS as AGENT_BACKUP_RESTORE_SCHEMA
from newsrs.agent_model_license_schema import STATEMENTS as AGENT_MODEL_LICENSE_SCHEMA
from newsrs.agent_visual_control_schema import STATEMENTS as AGENT_VISUAL_CONTROL_SCHEMA
from newsrs.agent_model_removal_schema import STATEMENTS as AGENT_MODEL_REMOVAL_SCHEMA
from newsrs.agent_sessions_schema import STATEMENTS as AGENT_SESSIONS_SCHEMA
from newsrs.agent_provider_changes_schema import STATEMENTS as AGENT_PROVIDER_CHANGES_SCHEMA
from newsrs.agent_manual_transfer_cancel_schema import STATEMENTS as AGENT_MANUAL_TRANSFER_CANCEL_SCHEMA
from newsrs.agent_model_partial_discard_schema import STATEMENTS as AGENT_MODEL_PARTIAL_DISCARD_SCHEMA
from newsrs.agent_engine_import_schema import STATEMENTS as AGENT_ENGINE_IMPORT_SCHEMA

from newsrs.agent_vst3_snapshot_delete_schema import STATEMENTS as AGENT_VST3_SNAPSHOT_DELETE_SCHEMA

from newsrs.agent_vst3_live_check_schema import STATEMENTS as AGENT_VST3_LIVE_CHECK_SCHEMA
from newsrs.creation_set_import_schema import STATEMENTS as CREATION_SET_IMPORT_SCHEMA
from newsrs.agent_library_creation_schema import STATEMENTS as AGENT_LIBRARY_CREATION_SCHEMA
from newsrs.agent_scene_library_schema import STATEMENTS as AGENT_SCENE_LIBRARY_SCHEMA
from newsrs.agent_lyric_edit_schema import STATEMENTS as AGENT_LYRIC_EDIT_SCHEMA
from newsrs.agent_library_edit_schema import STATEMENTS as AGENT_LIBRARY_EDIT_SCHEMA, PROMPT_STATEMENTS as AGENT_PROMPT_EDIT_SCHEMA
from newsrs.agent_backup_cleanup_schema import STATEMENTS as AGENT_BACKUP_CLEANUP_SCHEMA
from newsrs.agent_backup_upload_schema import STATEMENTS as AGENT_BACKUP_UPLOAD_SCHEMA
from newsrs.agent_work_link_cleanup_schema import STATEMENTS as AGENT_WORK_LINK_CLEANUP_SCHEMA
from newsrs.agent_stream_edit_schema import STATEMENTS as AGENT_STREAM_EDIT_SCHEMA
from newsrs.agent_prompt_creation_schema import STATEMENTS as AGENT_PROMPT_CREATION_SCHEMA
from newsrs.agent_job_cancellation_schema import STATEMENTS as AGENT_JOB_CANCELLATION_SCHEMA
from newsrs.agent_obs_vst_control_schema import STATEMENTS as AGENT_OBS_VST_CONTROL_SCHEMA
from newsrs.agent_obs_vst_dialog_schema import STATEMENTS as AGENT_OBS_VST_DIALOG_SCHEMA
from newsrs.agent_obs_scene_create_schema import STATEMENTS as AGENT_OBS_SCENE_CREATE_SCHEMA

from newsrs.local_lyric_receipt_schema import STATEMENTS as LOCAL_LYRIC_RECEIPT_SCHEMA

from newsrs.song_wizard_schema import STATEMENT as SONG_WIZARD_SCHEMA
from newsrs.catalog_deletion_schema import STATEMENTS as CATALOG_DELETION_SCHEMA
from newsrs.catalog_deletion_schema import TABLES as CATALOG_DELETION_TABLES
from newsrs.catalog_deletion_schema import LIBRARY_STATEMENTS, LIBRARY_TABLES, ensure_deletion_columns, ensure_track_purge_column

from newsrs.music_encoding import audio_name, ensure_audio_format_columns

SCHEMA = '0125_article_images'
VISUAL_PREVIOUS_0098 = '0098_agent_engine_import'
VISUAL_SCHEMAS = {'0016_visual_media', '0017_playback_lease', '0018_playback_report', '0019_visual_transition', '0020_lyric_sources', '0021_plugin_generation', '0022_visual_overlays', '0023_feed_conflicts', '0024_feed_conflict_records', '0025_job_retries', '0026_feed_assignments', '0027_feed_creations', '0028_playlist_rules', '0029_playback_history', '0030_playlist_autofill', '0031_vst3_derivations', '0032_vst3_publications', '0033_visual_text_layers', '0034_vst3_parameters', '0035_vst3_tail'}
VISUAL_SCHEMAS.add(SCHEMA)
VISUAL_SCHEMAS.add('0124_music_audio_format')
VISUAL_SCHEMAS.add('0122_track_audio_purge')
VISUAL_SCHEMAS.add('0123_suno_style_catalog')
VISUAL_SCHEMAS.add('0121_library_deletion')
VISUAL_SCHEMAS.add('0120_catalog_deletion')
VISUAL_SCHEMAS.add('0119_music_duration')
VISUAL_SCHEMAS.add('0118_song_wizard')
VISUAL_SCHEMAS.add('0117_local_lyric_receipts')
VISUAL_SCHEMAS.add('0116_agent_work_link_cleanup')
VISUAL_SCHEMAS.add('0115_agent_backup_upload')
VISUAL_SCHEMAS.add('0114_agent_backup_cleanup')
VISUAL_SCHEMAS.add('0113_agent_prompt_edits')
VISUAL_SCHEMAS.add('0112_agent_library_edits')
VISUAL_SCHEMAS.add('0111_local_player_buffering')
VISUAL_SCHEMAS.add('0110_agent_obs_scene_create')
VISUAL_SCHEMAS.add('0109_agent_obs_vst_dialog')
VISUAL_SCHEMAS.add('0108_agent_obs_vst_control')
VISUAL_SCHEMAS.add('0107_agent_job_cancellations')
VISUAL_SCHEMAS.add('0106_agent_prompt_creation')
VISUAL_SCHEMAS.add('0105_agent_stream_edits')
VISUAL_SCHEMAS.add('0104_agent_lyric_edits')
VISUAL_SCHEMAS.add('0103_agent_scene_library')
VISUAL_SCHEMAS.add('0102_agent_library_creations')
VISUAL_SCHEMAS.add('0101_creation_set_imports')
VISUAL_SCHEMAS.add('0100_vst3_live_check')
VISUAL_SCHEMAS.add('0099_vst3_snapshot_delete')
VISUAL_SCHEMAS.add(VISUAL_PREVIOUS_0098)
VISUAL_SCHEMAS.add('0036_vst3_settings')
VISUAL_SCHEMAS.add('0037_selection_rules')
VISUAL_SCHEMAS.add('0038_agent_decisions')
VISUAL_SCHEMAS.add('0039_vst3_chain')
VISUAL_SCHEMAS.add('0040_agent_playlist')
VISUAL_SCHEMAS.add('0041_access_events')
VISUAL_SCHEMAS.add('0042_alert_thresholds')
VISUAL_SCHEMAS.add('0043_yue_duration')
VISUAL_SCHEMAS.add('0044_alert_history')
VISUAL_SCHEMAS.add('0045_agent_lyrics')
VISUAL_SCHEMAS.add('0046_agent_job_events')
VISUAL_SCHEMAS.add('0047_agent_track_decisions')
VISUAL_SCHEMAS.add('0048_obs_alert_history')
VISUAL_SCHEMAS.add('0049_agent_scene_revisions')
VISUAL_SCHEMAS.add('0050_live_audio_alerts')
VISUAL_SCHEMAS.add('0051_music_styles')
VISUAL_SCHEMAS.add('0052_obs_metrics')
VISUAL_SCHEMAS.add('0053_creation_sets')
VISUAL_SCHEMAS.add('0054_agent_reviews')
VISUAL_SCHEMAS.add('0055_agent_playlist_rules')
VISUAL_SCHEMAS.add('0056_agent_prompt_metadata')
VISUAL_SCHEMAS.add('0057_agent_article_review')
VISUAL_SCHEMAS.add('0058_agent_playlist_changes')
VISUAL_SCHEMAS.add('0059_agent_lyric_review')
VISUAL_SCHEMAS.add('0060_agent_obs_video_review')
VISUAL_SCHEMAS.add('0061_agent_stream_control')
VISUAL_SCHEMAS.add('0062_agent_scene_control')
VISUAL_SCHEMAS.add('0063_agent_obs_sync')
VISUAL_SCHEMAS.add('0064_agent_alert_settings')
VISUAL_SCHEMAS.add('0065_agent_feed_creations')
VISUAL_SCHEMAS.add('0066_agent_feed_updates')
VISUAL_SCHEMAS.add('0067_agent_feed_rules')
VISUAL_SCHEMAS.add('0068_agent_prompt_imports')
VISUAL_SCHEMAS.add('0069_gpu_metrics')
VISUAL_SCHEMAS.add('0070_agent_feed_refresh')
VISUAL_SCHEMAS.add('0071_agent_feed_delete')
VISUAL_SCHEMAS.add('0072_agent_opml')
VISUAL_SCHEMAS.add('0073_agent_feed_conflict')
VISUAL_SCHEMAS.add('0074_local_player_report')
VISUAL_SCHEMAS.add('0075_agent_local_control')
VISUAL_SCHEMAS.add('0076_agent_local_start')
VISUAL_SCHEMAS.add('0077_agent_hls_control')
VISUAL_SCHEMAS.add('0078_agent_model_selection')
VISUAL_SCHEMAS.add('0079_agent_model_verify')
VISUAL_SCHEMAS.add('0080_agent_music_start')
VISUAL_SCHEMAS.add('0081_agent_visual_import')
VISUAL_SCHEMAS.add('0082_agent_visual_delete')
VISUAL_SCHEMAS.add('0083_agent_vst3_settings')
VISUAL_SCHEMAS.add('0084_agent_vst3_scan')
VISUAL_SCHEMAS.add('0085_agent_vst3_render')
VISUAL_SCHEMAS.add('0086_agent_vst3_recovery')
VISUAL_SCHEMAS.add('0087_agent_vst3_preview')
VISUAL_SCHEMAS.add('0088_agent_backup_create')
VISUAL_SCHEMAS.add('0089_agent_backup_verify')
VISUAL_SCHEMAS.add('0090_agent_backup_restore')
VISUAL_SCHEMAS.add('0091_agent_model_license')
VISUAL_SCHEMAS.add('0092_agent_visual_control')
VISUAL_SCHEMAS.add('0093_agent_model_removal')
VISUAL_SCHEMAS.add('0094_agent_sessions')
VISUAL_SCHEMAS.add('0095_agent_provider_changes')
VISUAL_SCHEMAS.add('0096_manual_transfer_cancel')
VISUAL_SCHEMAS.add('0097_model_partial_discard')
RESTORE_SCHEMAS = {'0013_model_settings', '0014_lyric_providers', '0015_stream_profiles', *VISUAL_SCHEMAS}
BUFFER = 1024 * 1024
MAX_DB = 2 * 1024**3
MAX_ASSET = 512 * 1024**2
MAX_ASSETS = 50000
MAX_VISUALS = 50000
MAX_VISUAL_SIZE = 1024**3
MAX_MANIFEST = 16 * 1024**2
MAX_TOTAL = 1024**4
DISK_RESERVE = 128 * 1024**2


class BackupError(Exception):
    pass


def _uuid(value):
    try:
        return str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _db_info(path: Path, expected_schema: str | None = None):
    expected_schema = expected_schema or SCHEMA
    try:
        with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA query_only=ON')
            db.create_function('newsrs_casefold', 1, lambda value: value.casefold() if value else '', deterministic=True)
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise BackupError('Kontrola integrity databáze neprošla.')
            if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
                raise BackupError('Databáze obsahuje neplatné vazby.')
            if db.execute('SELECT version_num FROM alembic_version').fetchall() != [(expected_schema,)]:
                raise BackupError('Verze databáze neodpovídá této verzi aplikace.')
            if int(expected_schema[:4]) >= 118:
                from newsrs.song_wizard import validate_backup
                db.row_factory = sqlite3.Row
                try: validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Uložené postupy skladeb nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 117:
                mismatch = db.execute("""SELECT 1 FROM local_lyric_receipts AS receipt
                    JOIN lyric_revisions AS result ON result.id = receipt.result_revision_id
                    LEFT JOIN lyric_revisions AS previous ON previous.id = receipt.expected_revision_id
                    WHERE result.document_id <> receipt.document_id
                       OR previous.document_id <> receipt.document_id
                       OR (receipt.operation = 'create' AND (result.sequence <> 1 OR result.status <> 'draft'))
                       OR (receipt.operation = 'approve' AND (result.status <> 'approved'
                           OR result.title <> previous.title OR result.body <> previous.body))
                       OR (receipt.operation <> 'create' AND result.id <> previous.id
                           AND result.sequence <> previous.sequence + 1)
                       OR (receipt.operation = 'edit' AND result.id <> previous.id AND result.status <> 'draft')
                       OR receipt.request_sha256 GLOB '*[^0-9a-f]*'
                    LIMIT 1""").fetchone()
                if mismatch:
                    raise BackupError('Potvrzení ručních zápisů textů nejsou platná.')
            if int(expected_schema[:4]) >= 116:
                from newsrs.agent_work_link_cleanup import validate_backup
                db.row_factory = sqlite3.Row
                try: validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o úklid pracovních odkazů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 115:
                from newsrs.agent_backup_upload import validate_backup
                db.row_factory = sqlite3.Row
                try: validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Záznamy nahrávání záloh nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 114:
                from newsrs.agent_backup_cleanup import validate_backup
                db.row_factory = sqlite3.Row
                try: validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o úklid dočasných kopií nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 112:
                from newsrs.agent_library_edit import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db,include_prompt=int(expected_schema[:4])>=113)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení úprav promptů, stylů nebo sad nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 110:
                from newsrs.agent_obs_scene_create_review import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o vytvoření OBS scény nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 108:
                from newsrs.agent_obs_vst_control import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db,include_dialog=int(expected_schema[:4])>=109)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o změnu VST2 filtrů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 107:
                from newsrs.agent_jobs import validate_cancellation_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_cancellation_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení storen hudebních úloh nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 106:
                from newsrs.agent_prompt_creation import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení vytvoření promptů nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 105:
                from newsrs.agent_stream_history import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení úprav streamovacích profilů nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 104:
                from newsrs.agent_lyric_edit import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení úprav textů nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 103:
                from newsrs.agent_scene_library import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti změn scén nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 102:
                from newsrs.agent_library_creation import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení vytvoření stylů a sad nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 101:
                from newsrs.creation_set_import import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení importu sad nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 100:
                from newsrs.agent_vst3_live_check import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o VST3 zkoušku nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 99:
                from newsrs.agent_vst3_snapshot_delete import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o odstranění VST3 kopií nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 98:
                from newsrs.agent_engine_import import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o převzetí enginu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 97:
                from newsrs.agent_model_partial_discard import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o odstranění rozpracovaných souborů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 96:
                from newsrs.agent_manual_transfer_cancel import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o zastavení přenosu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 95:
                from newsrs.agent_provider_changes import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o změnu klíče nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 94:
                from newsrs.agent_sessions import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o správu relací nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 93:
                from newsrs.agent_model_removal import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o odstranění modelu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 92:
                from newsrs.agent_visual_control import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti obrazového mostu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 91:
                from newsrs.agent_model_license import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o modelové podmínky nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 90:
                from newsrs.agent_backup_restore import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o obnovu záloh nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 89:
                from newsrs.agent_backup_verify import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Kontroly záloh nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 88:
                from newsrs.agent_backup_create import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o zálohu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 87:
                from newsrs.agent_vst3_preview import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o VST3 náhled nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 86:
                from newsrs.agent_vst3_recovery import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o obnovu VST3 nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 85:
                from newsrs.agent_vst3_render import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o VST3 zpracování nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 84:
                from newsrs.agent_vst3_scan import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o sken VST3 nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 83:
                from newsrs.agent_vst3_settings import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Agentní změny VST3 nastavení nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 82:
                from newsrs.agent_visual_delete import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o odstranění médií nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 81:
                from newsrs.agent_visual_import import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o import médií nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 80:
                from newsrs.agent_music_start import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o spuštění hudby nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 79:
                from newsrs.agent_model_verify import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Kontroly modelů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 78:
                from newsrs.agent_model_selection import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti výběru modelu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 77:
                from newsrs.agent_hls_control import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti HLS mostu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 76:
                from newsrs.agent_local_start import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o spuštění přehrávače nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 75:
                from newsrs.agent_local_control import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti místního přehrávače nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 73:
                from newsrs.agent_feed_conflict import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti o řešení sporných položek nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 72:
                from newsrs.agent_opml import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti importu OPML nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 71:
                from newsrs.agent_feed_delete import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti odstranění zdrojů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 70:
                from newsrs.agent_feed_refresh import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti načítání zdrojů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 68:
                from newsrs.agent_prompt_transfer import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení importu promptů nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 67:
                from newsrs.agent_feed_rule import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti pravidel výběru zdrojů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 66:
                from newsrs.agent_feed_update import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti změn zdrojů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 65:
                from newsrs.agent_feed_create import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Potvrzení založení zdrojů nejsou platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 64:
                from newsrs.agent_alert_settings import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Žádosti nastavení upozornění nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 63:
                from newsrs.agent_obs_sync import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti synchronizace OBS nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 62:
                from newsrs.agent_scene_control import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti řízení scén nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 61:
                from newsrs.agent_stream_control import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti řízení přenosu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 60:
                from newsrs.agent_obs_video_review import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti OBS nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 59:
                from newsrs.agent_lyric_review import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti schvalování textů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 58:
                from newsrs.agent_playlist_changes import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti změn playlistu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 57:
                from newsrs.agent_article_review import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti pro zprávy nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 56:
                from newsrs.agent_prompt_metadata import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Verze nebo žádosti metadat promptů nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 55:
                from newsrs.agent_playlist_rules import validate_backup
                db.row_factory = sqlite3.Row
                try:
                    validate_backup(db)
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti agenta o změnu playlistu nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 54:
                from newsrs.agent_review import valid_backup_policy, valid_backup_review, MAX_REVIEWS
                db.row_factory = sqlite3.Row
                try:
                    policies = db.execute('SELECT * FROM agent_review_policy LIMIT 2').fetchall()
                    reviews = db.execute('SELECT * FROM agent_track_reviews LIMIT ?', (MAX_REVIEWS + 1,)).fetchall()
                    if len(policies) > 1 or len(reviews) > MAX_REVIEWS: raise ValueError
                    for row in policies: valid_backup_policy(dict(row))
                    for row in reviews: valid_backup_review(dict(row))
                    if reviews and not policies: raise ValueError
                    if db.execute('''SELECT 1 FROM agent_track_reviews r
                        LEFT JOIN track_decisions d ON d.artifact_id=r.artifact_id AND d.sequence=r.result_sequence AND d.decision=r.decision
                        LEFT JOIN track_agent_decisions a ON a.decision_id=d.id
                        WHERE r.status='accepted' AND (d.id IS NULL OR a.decision_id IS NULL) LIMIT 1''').fetchone(): raise ValueError
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Pravidla nebo žádosti agentních rozhodnutí nejsou platné.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 53:
                from newsrs.creation_sets import SetContent
                db.row_factory = sqlite3.Row
                sets = db.execute('SELECT id FROM creation_sets').fetchall()
                try:
                    for item in sets:
                        identifier = item['id']
                        rows = db.execute('SELECT * FROM creation_set_revisions WHERE set_id=? ORDER BY sequence', (identifier,)).fetchall()
                        if not _uuid(identifier) or not rows: raise ValueError
                        for sequence, row in enumerate(rows, 1):
                            if not _uuid(row['id']) or row['sequence'] != sequence or row['enabled'] not in (0,1) or row['prevent_early_end'] not in (0,1): raise ValueError
                            content = {field: row[field] for field in SetContent.model_fields}
                            content['enabled'] = bool(content['enabled']); content['prevent_early_end'] = bool(content['prevent_early_end'])
                            parsed = SetContent.model_validate(content)
                            if parsed.model_dump() != content: raise ValueError
                except (TypeError, ValueError, OverflowError, KeyError):
                    raise BackupError('Knihovna sad není platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 120:
                deletion_tables = CATALOG_DELETION_TABLES + LIBRARY_TABLES if int(expected_schema[:4]) >= 121 else CATALOG_DELETION_TABLES
                for table in deletion_tables:
                    for (value,) in db.execute(f'SELECT deleted_at FROM {table} WHERE deleted_at IS NOT NULL'):
                        try:
                            saved = datetime.fromisoformat(value.replace('Z', '+00:00'))
                            if saved.tzinfo is None or value != saved.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z'):
                                raise ValueError
                        except (TypeError, ValueError, AttributeError, OverflowError):
                            raise BackupError('Datum smazání položky v katalogu není platné.') from None
                if int(expected_schema[:4]) >= 121 and db.execute('''SELECT 1 FROM playlist_entries AS entry
                    JOIN music_artifacts AS track ON track.id = entry.artifact_id WHERE track.deleted_at IS NOT NULL LIMIT 1''').fetchone():
                    raise BackupError('Playlist obsahuje smazanou skladbu.')
            if int(expected_schema[:4]) >= 52:
                from newsrs.obs_metrics import valid_sample, MAX_SAMPLES
                db.row_factory = sqlite3.Row
                rows = db.execute('SELECT * FROM obs_metric_samples ORDER BY id DESC LIMIT ?', (MAX_SAMPLES + 1,)).fetchall()
                try:
                    if len(rows) > MAX_SAMPLES: raise ValueError
                    for row in rows: valid_sample(dict(row))
                except (TypeError, ValueError, OverflowError):
                    raise BackupError('Historie metrik OBS není platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 51:
                styles = db.execute('SELECT id FROM music_styles').fetchall()
                for (style_id,) in styles:
                    revisions = db.execute('SELECT id, sequence, name, description, instruction, enabled FROM music_style_revisions WHERE style_id=? ORDER BY sequence', (style_id,)).fetchall()
                    if not _uuid(style_id) or not revisions:
                        raise BackupError('Knihovna hudebních stylů není platná.')
                    for sequence, (revision_id, actual, name, description, instruction, enabled) in enumerate(revisions, 1):
                        if (not _uuid(revision_id) or actual != sequence or enabled not in (0, 1)
                                or not isinstance(name, str) or not 1 <= len(name) <= 160 or name != name.strip()
                                or not isinstance(description, str) or len(description) > 1000 or description != description.strip()
                                or not isinstance(instruction, str) or not 1 <= len(instruction) <= 500 or instruction != instruction.strip()
                                or any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in name + description + instruction)):
                            raise BackupError('Verze hudebního stylu není platná.')
            if int(expected_schema[:4]) >= 50:
                from newsrs.live_alert_history import valid_row as valid_live_row, MAX_EVENTS as LIVE_MAX_EVENTS
                db.row_factory = sqlite3.Row
                observed = db.execute('SELECT key,state,observed_at FROM live_alert_observation LIMIT 3').fetchall()
                events = db.execute('SELECT id,key,state,observed_at FROM live_alert_events LIMIT ?', (LIVE_MAX_EVENTS + 1,)).fetchall()
                try:
                    if (len(observed) not in (0,2) or len(events) > LIVE_MAX_EVENTS
                            or len({r['key'] for r in observed}) != len(observed)
                            or len({r['observed_at'] for r in observed}) > 1): raise ValueError
                    for row in observed: valid_live_row(dict(row))
                    for row in events: valid_live_row(dict(row), event=True)
                except (AttributeError, TypeError, ValueError, OverflowError):
                    raise BackupError('Historie průběžného zvuku není platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 49:
                if db.execute('''SELECT 1 FROM visual_scene_agent_revisions a
                    LEFT JOIN visual_scene_revisions r ON r.scene_id=a.scene_id AND r.sequence=a.sequence
                    WHERE r.scene_id IS NULL OR a.sequence < 1 LIMIT 1''').fetchone():
                    raise BackupError('Původ verze scény není platný.')
            if int(expected_schema[:4]) >= 48:
                from newsrs.obs_alert_history import valid_row, MAX_EVENTS as OBS_MAX_EVENTS
                db.row_factory = sqlite3.Row
                monitor = db.execute('SELECT enabled,revision,state,last_attempt_at,last_success_at FROM obs_alert_monitor LIMIT 2').fetchall()
                events = db.execute('SELECT id,state,observed_at FROM obs_alert_events LIMIT ?', (OBS_MAX_EVENTS + 1,)).fetchall()
                try:
                    if len(monitor) > 1 or len(events) > OBS_MAX_EVENTS: raise ValueError
                    for row in monitor: valid_row(dict(row))
                    for row in events: valid_row(dict(row), event=True)
                except (AttributeError, TypeError, ValueError, OverflowError):
                    raise BackupError('Historie sledování OBS není platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 47:
                if db.execute('''SELECT 1 FROM track_agent_decisions a
                    LEFT JOIN track_decisions d ON d.id=a.decision_id
                    WHERE d.id IS NULL OR d.decision NOT IN ('approved','rejected','draft') OR d.sequence < 1 LIMIT 1''').fetchone():
                    raise BackupError('Původ rozhodnutí o skladbě není platný.')
            if int(expected_schema[:4]) >= 46:
                if db.execute('''SELECT 1 FROM generation_job_agent_events a
                    LEFT JOIN generation_job_events e ON e.id=a.event_id
                    WHERE e.id IS NULL OR e.event NOT IN ('queued','cancel_requested','cancelled')
                       OR (e.event='queued' AND e.sequence != 1) LIMIT 1''').fetchone():
                    raise BackupError('Původ události hudební úlohy není platný.')
            if int(expected_schema[:4]) >= 45:
                for revision_id, operation, key, digest, sequence, status, document_origin, generated in db.execute('''
                    SELECT a.revision_id,a.operation,a.request_key,a.request_sha256,r.sequence,r.status,d.origin,
                           EXISTS(SELECT 1 FROM lyric_generations g WHERE g.document_id=d.id)
                    FROM lyric_agent_revisions a
                    LEFT JOIN lyric_revisions r ON r.id=a.revision_id
                    LEFT JOIN lyric_documents d ON d.id=r.document_id'''):
                    if (not _uuid(revision_id) or status != 'draft'
                            or (operation == 'create' and (sequence != 1 or document_origin != 'manual' or generated
                                or not _uuid(key) or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)))
                            or (operation == 'edit' and (not isinstance(sequence, int) or sequence < 2 or key is not None or digest is not None))
                            or operation not in ('create', 'edit')):
                        raise BackupError('Původ textu agenta není platný.')
            if int(expected_schema[:4]) >= 44:
                from newsrs.alert_history import _valid_row, KEYS, MAX_EVENTS
                db.row_factory = sqlite3.Row
                observed = db.execute('SELECT key,state,coverage,observed_at FROM alert_observation_state LIMIT 5').fetchall()
                events = db.execute('SELECT id,key,state,coverage,observed_at FROM alert_events LIMIT ?', (MAX_EVENTS + 1,)).fetchall()
                try:
                    if (len(observed) not in (0, len(KEYS)) or len(events) > MAX_EVENTS
                            or len({r['key'] for r in observed}) != len(observed)
                            or len({r['observed_at'] for r in observed}) > 1):
                        raise ValueError
                    for row in [*observed, *events]:
                        _valid_row(dict(row))
                except (AttributeError, TypeError, ValueError, OverflowError):
                    raise BackupError('Historie upozornění není platná.') from None
                db.row_factory = None
            if int(expected_schema[:4]) >= 43:
                if db.execute("SELECT 1 FROM generation_jobs WHERE typeof(prevent_early_end)!='integer' OR prevent_early_end NOT IN (0,1) OR (prevent_early_end=1 AND engine!='yue2_len') OR (prevent_early_end=0 AND engine='yue2_len') LIMIT 1").fetchone():
                    raise BackupError('Volba délky hudební úlohy není platná.')
            if int(expected_schema[:4]) >= 42:
                rows = db.execute('SELECT id,revision,disk_warning_mib,disk_critical_mib,gpu_warning_c,gpu_critical_c FROM alert_thresholds LIMIT 2').fetchall()
                if len(rows) > 1 or any(type(v) is not int for row in rows for v in row) or any(
                    not (i == 1 and 1 <= rev <= 2147483647 and 1 <= dc < dw <= 1048576
                         and 30 <= gw < gc <= 120) for i,rev,dw,dc,gw,gc in rows):
                    raise BackupError('Nastavení prahů upozornění není platné.')
            if int(expected_schema[:4]) >= 41:
                for identifier, stamp, action, session_ref in db.execute('SELECT id,created_at,action,session_ref FROM access_events'):
                    try:
                        date = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                        valid_ref = isinstance(session_ref, str) and re.fullmatch('[0-9a-f]{32}', session_ref) is not None
                        needs_ref = action in ('login_accepted','logout')
                        if (type(identifier) is not int or not 1 <= identifier <= 2**53-1 or date.tzinfo is None or
                                date.utcoffset() != timezone.utc.utcoffset(date) or
                                date.isoformat(timespec='microseconds').replace('+00:00','Z') != stamp or
                                action not in ('login_accepted','login_rejected','login_limited','login_error','logout') or
                                (needs_ref and not valid_ref) or (not needs_ref and session_ref is not None)):
                            raise ValueError
                    except (TypeError, ValueError, AttributeError, OverflowError):
                        raise BackupError('Historie přístupů není platná.') from None
            if int(expected_schema[:4]) >= 40:
                if db.execute("""SELECT 1 FROM playlist_agent_events a
                    LEFT JOIN playlist_events e ON e.id=a.event_id
                    WHERE e.id IS NULL OR e.origin != 'manual' LIMIT 1""").fetchone():
                    raise BackupError('Původ změny playlistu agenta není platný.')
            if int(expected_schema[:4]) >= 38:
                if db.execute('''SELECT 1 FROM article_agent_decisions a
                    LEFT JOIN article_decisions d ON d.id=a.decision_id
                    LEFT JOIN article_revisions r ON r.id=d.revision_id AND r.article_id=d.article_id
                    LEFT JOIN article_auto_selections s ON s.decision_id=a.decision_id
                    WHERE d.id IS NULL OR r.id IS NULL OR s.decision_id IS NOT NULL
                       OR d.decision NOT IN ('selected','rejected','deferred') LIMIT 1''').fetchone():
                    raise BackupError('Původ rozhodnutí agenta není platný.')
            if int(expected_schema[:4]) >= 37:
                bad_rule = db.execute('''SELECT 1 FROM feed_selection_rules r LEFT JOIN feeds f ON f.id=r.feed_id
                    WHERE f.id IS NULL OR typeof(r.enabled)!='integer' OR r.enabled NOT IN (0,1)
                    OR typeof(r.revision)!='integer' OR r.revision NOT BETWEEN 1 AND 2147483647
                    OR (r.max_age_hours IS NOT NULL AND (typeof(r.max_age_hours)!='integer' OR r.max_age_hours NOT BETWEEN 1 AND 720)) LIMIT 1''').fetchone()
                bad_event = db.execute('''SELECT 1 FROM article_auto_selections e
                    LEFT JOIN article_decisions d ON d.id=e.decision_id
                    LEFT JOIN article_revisions r ON r.id=d.revision_id AND r.article_id=d.article_id
                    WHERE d.id IS NULL OR d.decision!='selected' OR r.id IS NULL
                    OR typeof(e.rule_revision)!='integer' OR e.rule_revision NOT BETWEEN 1 AND 2147483647
                    OR (e.max_age_hours IS NOT NULL AND (typeof(e.max_age_hours)!='integer' OR e.max_age_hours NOT BETWEEN 1 AND 720)) LIMIT 1''').fetchone()
                if bad_rule or bad_event:
                    raise BackupError('Pravidla automatického výběru nebo jejich historie nejsou platné.')
                try:
                    for raw, updated in db.execute('SELECT terms_json,updated_at FROM feed_selection_rules'):
                        decode_terms(raw)
                        moment = datetime.fromisoformat(updated.replace('Z', '+00:00'))
                        if moment.tzinfo is None or moment.utcoffset() is None:
                            raise ValueError()
                    for raw, matched in db.execute('SELECT terms_json,matched_term FROM article_auto_selections'):
                        terms = decode_terms(raw)
                        if (terms and matched not in terms) or (not terms and matched is not None):
                            raise ValueError()
                except (ValueError, TypeError, AttributeError, OverflowError):
                    raise BackupError('Pravidla automatického výběru nebo jejich historie nejsou platné.') from None
            if int(expected_schema[:4]) >= 36:
                if db.execute('''SELECT 1 FROM vst3_parameter_settings WHERE typeof(id)!='text' OR length(id)!=36
                    OR typeof(name)!='text' OR length(name) NOT BETWEEN 1 AND 120
                    OR typeof(name_key)!='text' OR length(name_key) NOT BETWEEN 1 AND 360
                    OR typeof(snapshot_signature)!='text' OR length(snapshot_signature)!=64
                    OR typeof(class_id)!='text' OR length(class_id)!=32
                    OR typeof(parameters_json)!='text' OR length(parameters_json)>8192
                    OR typeof(tail_seconds)!='integer' OR tail_seconds NOT BETWEEN 0 AND 10
                    OR typeof(created_at)!='text' OR length(created_at) NOT BETWEEN 20 AND 32 LIMIT 1''').fetchone():
                    raise BackupError('Uložené VST3 nastavení není platné.')
                rows = db.execute('SELECT id,name,name_key,snapshot_signature,class_id,parameters_json,tail_seconds,created_at FROM vst3_parameter_settings LIMIT ?', (MAX_SETTINGS + 1,)).fetchall()
                if len(rows) > MAX_SETTINGS:
                    raise BackupError('Příliš mnoho uložených VST3 nastavení.')
                counts = {}; seen = set()
                for identifier, name, key, signature, class_id, parameters, tail, created in rows:
                    try:
                        if (not _uuid(identifier) or not isinstance(name, str) or clean_name(name) != name or key != name.casefold()
                                or not isinstance(signature, str) or re.fullmatch('[a-f0-9]{64}', signature) is None
                                or not isinstance(class_id, str) or re.fullmatch('[A-F0-9]{32}', class_id) is None
                                or type(tail) is not int or not 0 <= tail <= 10 or not isinstance(created, str)):
                            raise ValueError()
                        timestamp = datetime.fromisoformat(created.replace('Z', '+00:00'))
                        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                            raise ValueError()
                        decode_parameters(parameters)
                    except (ValueError, TypeError, OverflowError):
                        raise BackupError('Uložené VST3 nastavení není platné.') from None
                    combination = (signature, class_id); counts[combination] = counts.get(combination, 0) + 1
                    identity = (*combination, key)
                    if identity in seen:
                        raise BackupError('Duplicitní název VST3 nastavení.')
                    seen.add(identity)
                    if counts[combination] > MAX_PER_EFFECT:
                        raise BackupError('Příliš mnoho nastavení jednoho VST3 efektu.')
            if int(expected_schema[:4]) >= 35:
                for table in ('vst3_derivations', 'vst3_publications'):
                    if db.execute(f'''SELECT 1 FROM {table} d
                        LEFT JOIN music_artifacts src ON src.id=d.source_artifact_id
                        {'LEFT JOIN music_artifacts out ON out.id=d.artifact_id' if table == 'vst3_derivations' else ''}
                        WHERE typeof(d.tail_seconds)!='integer' OR d.tail_seconds NOT BETWEEN 0 AND 10
                          OR typeof(src.frames)!='integer' OR src.frames NOT BETWEEN 1 AND 28800000
                          OR typeof({'out.frames' if table == 'vst3_derivations' else 'd.frames'})!='integer'
                          OR {'out.frames' if table == 'vst3_derivations' else 'd.frames'} NOT BETWEEN 1 AND 28800000
                          OR src.id IS NULL OR {'out.id IS NULL OR out.frames' if table == 'vst3_derivations' else 'd.frames'} != src.frames + d.tail_seconds*48000
                        LIMIT 1''').fetchone():
                        raise BackupError('Délka dozvuku VST3 kopie není platná.')
                if db.execute('''SELECT 1 FROM vst3_publications p JOIN vst3_derivations d ON d.request_id=p.request_id
                                 WHERE p.tail_seconds != d.tail_seconds LIMIT 1''').fetchone():
                    raise BackupError('Dozvuk rozpracované a uložené VST3 kopie nesouhlasí.')
            if int(expected_schema[:4]) >= 34:
                for table in ('vst3_derivations', 'vst3_publications'):
                    for (parameters,) in db.execute(f'SELECT parameters_json FROM {table}'):
                        try: decode_parameters(parameters)
                        except ValueError: raise BackupError('Parametry VST3 kopie nejsou platné.') from None
                if db.execute('''SELECT 1 FROM vst3_publications p JOIN vst3_derivations d ON d.request_id=p.request_id
                                 WHERE p.parameters_json != d.parameters_json LIMIT 1''').fetchone():
                    raise BackupError('Parametry rozpracované a uložené VST3 kopie nesouhlasí.')
            if int(expected_schema[:4]) >= 33:
                for content, color, background, alignment, position, x, y, width, size, opacity in db.execute('SELECT content,color,background,alignment,position,x_percent,y_percent,width_percent,size_percent,opacity_percent FROM visual_scene_text_layers'):
                    if (not isinstance(content, str) or not 1 <= len(content) <= 300 or not content.strip()
                            or any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in content)
                            or not isinstance(color, str) or not re.fullmatch(r'#[0-9A-F]{6}', color)
                            or background not in ('none', 'dark') or alignment not in ('left', 'center', 'right')
                            or any(type(value) is not int for value in (position, x, y, width, size, opacity))):
                        raise BackupError('Textová vrstva scény není platná.')
            if int(expected_schema[:4]) >= 30:
                setting = db.execute('SELECT auto_add_approved FROM playlist_rules').fetchall()
                if any(type(value) is not int or value not in (0, 1) for (value,) in setting):
                    raise BackupError('Automatické pravidlo playlistu není platné.')
                invalid_origin = db.execute("SELECT 1 FROM playlist_events WHERE origin NOT IN ('manual', 'approval') OR (origin='approval' AND action!='added') LIMIT 1").fetchone()
                if invalid_origin:
                    raise BackupError('Původ změny playlistu není platný.')
            if int(expected_schema[:4]) >= 29:
                for identifier, entry, artifact, created in db.execute(
                        'SELECT id, entry_id, artifact_id, created_at FROM playlist_playback_events'):
                    try:
                        stamp = datetime.fromisoformat(created.replace('Z', '+00:00'))
                        valid_time = (stamp.tzinfo is not None and
                                      stamp.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z') == created)
                    except (ValueError, TypeError, AttributeError, OverflowError):
                        valid_time = False
                    if not (_uuid(identifier) and _uuid(entry) and _uuid(artifact) and valid_time):
                        raise BackupError('Historie přehrávání obsahuje neplatný záznam.')
            if int(expected_schema[:4]) >= 28:
                rules = db.execute('SELECT id, repeat, skip_invalid, revision FROM playlist_rules LIMIT 2').fetchall()
                if (len(rules) > 1 or any(identifier != 'main' or type(repeat) is not int or repeat not in (0, 1)
                    or type(skip) is not int or skip not in (0, 1) or type(revision) is not int
                    or not 0 < revision <= 2_147_483_647 for identifier, repeat, skip, revision in rules)):
                    raise BackupError('Uložená pravidla playlistu nejsou platná.')
            if int(expected_schema[:4]) >= 26:
                invalid_assignment = db.execute('''SELECT 1 FROM feed_conflict_records c
                    LEFT JOIN feed_conflict_assignments x ON x.id=c.active_assignment_id AND x.conflict_id=c.id
                    WHERE c.active_assignment_id IS NOT NULL AND (c.ignored_at IS NULL OR x.id IS NULL)
                    UNION ALL
                    SELECT 1 FROM feed_conflict_assignments x
                    JOIN feed_conflict_records c ON c.id=x.conflict_id
                    JOIN articles a ON a.id=x.article_id
                    JOIN article_revisions p ON p.id=x.previous_revision_id
                    JOIN article_revisions n ON n.id=x.result_revision_id
                    WHERE a.feed_id!=c.feed_id OR p.article_id!=a.id OR n.article_id!=a.id LIMIT 1''').fetchone()
                if invalid_assignment:
                    raise BackupError('Databáze obsahuje neplatné přiřazení zprávy.')
                for snapshot_text, article_id, previous_id, result_id, guard, identity, sequence, title, summary, external_id, url, published in db.execute('''SELECT
                    c.snapshot,x.article_id,x.previous_revision_id,x.result_revision_id,x.guard_fingerprint,
                    a.identity_key,n.sequence,n.title,n.summary,n.external_id,n.url,n.published_at
                    FROM feed_conflict_assignments x JOIN feed_conflict_records c ON c.id=x.conflict_id
                    JOIN articles a ON a.id=x.article_id JOIN article_revisions n ON n.id=x.result_revision_id'''):
                    try:
                        snapshot = json.loads(snapshot_text)
                        if not snapshot['candidates']:
                            item = snapshot['item']
                            if (int(expected_schema[:4]) < 27 or previous_id != result_id or sequence != 1
                                    or (identity, title, summary, external_id, url, published) !=
                                    (item['identity_key'], item['title'], item['summary'], item['external_id'], item['url'], item['published_at'])):
                                raise ValueError
                            snapshot['candidates'] = [{'id': article_id, 'revision_id': result_id}]
                            checked_guard = creation_guard(snapshot)
                        else:
                            candidate = next(c for c in snapshot['candidates'] if c['id'] == article_id)
                            if candidate['revision_id'] != previous_id:
                                raise ValueError
                            candidate['revision_id'] = result_id
                            checked_guard = assignment_guard(snapshot)
                        if checked_guard != guard:
                            raise ValueError
                    except (ValueError, TypeError, KeyError, StopIteration, AttributeError, RecursionError):
                        raise BackupError('Databáze obsahuje neplatné přiřazení zprávy.') from None
            purge_columns = 'a.audio_purge, a.deleted_at' if int(expected_schema[:4]) >= 122 else 'NULL, NULL'
            formats = "a.audio_format, j.audio_format" if int(expected_schema[:4]) >= 124 else "'wav', 'wav'"
            if int(expected_schema[:4]) >= 124 and db.execute(
                    "SELECT 1 FROM generation_jobs WHERE audio_format IS NULL OR audio_format NOT IN ('wav', 'flac') LIMIT 1").fetchone():
                raise BackupError('Zadání skladby obsahuje neplatný formát zvuku.')
            rows = db.execute(f'''SELECT a.id, a.size_bytes, a.sha256, j.status, j.result_id, {purge_columns}, {formats}
                FROM music_artifacts AS a LEFT JOIN generation_jobs AS j ON j.id=a.job_id ORDER BY a.id LIMIT ?''', (MAX_ASSETS + 1,)).fetchall()
            if len(rows) > MAX_ASSETS:
                raise BackupError('Záloha obsahuje příliš mnoho skladeb.')
            artifacts = []
            for identifier, size, digest, status, result_id, purge, deleted, encoding, requested in rows:
                if (not _uuid(identifier) or type(size) is not int or not 0 < size <= MAX_ASSET
                    or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
                    or status != 'succeeded' or result_id != identifier
                    or encoding not in ('wav', 'flac') or encoding != requested):
                    raise BackupError('Záznam skladby v databázi není platný.')
                if purge is not None:
                    if purge not in ('pending', 'done') or deleted is None:
                        raise BackupError('Záznam trvalého smazání skladby není platný.')
                    if purge == 'pending':
                        raise BackupError('Dokončete trvalé smazání skladby v části Smazané a zopakujte zálohu.')
                    continue
                item = {'id': identifier, 'size': size, 'sha256': digest}
                if encoding != 'wav':
                    item['audio_format'] = encoding
                artifacts.append(item)
            dangling = db.execute('''SELECT 1 FROM generation_jobs AS j LEFT JOIN music_artifacts AS a ON a.id=j.result_id
                WHERE j.status='succeeded' AND (a.id IS NULL OR a.job_id != j.id) LIMIT 1''').fetchone()
            if dangling:
                raise BackupError('Databáze odkazuje na chybějící záznam skladby.')
            if int(expected_schema[:4]) < 31 and db.execute("SELECT 1 FROM generation_jobs WHERE engine='vst3' LIMIT 1").fetchone():
                raise BackupError('Starší verze databáze nemůže obsahovat VST3 kopie.')
            if int(expected_schema[:4]) >= 31:
                old_schema = int(expected_schema[:4]) < 39
                bad_derivation = db.execute('''SELECT 1 FROM vst3_derivations AS d
                    LEFT JOIN music_artifacts AS a ON a.id=d.artifact_id
                    LEFT JOIN generation_jobs AS j ON j.id=a.job_id
                    LEFT JOIN music_artifacts AS src ON src.id=d.source_artifact_id
                    LEFT JOIN generation_jobs AS sj ON sj.id=src.job_id
                    LEFT JOIN track_decisions AS sd ON sd.artifact_id=src.id AND sd.sequence=d.source_decision_sequence
                    WHERE a.id IS NULL OR src.id IS NULL OR j.id IS NULL OR sj.id IS NULL OR j.engine!='vst3'
                       OR (? AND sj.engine='vst3')
                       OR (NOT ? AND (j.status!='succeeded' OR j.result_id IS NOT a.id
                           OR sj.status!='succeeded' OR sj.result_id IS NOT src.id))
                       OR j.lyric_revision_id!=sj.lyric_revision_id OR d.source_sha256!=src.sha256
                       OR sd.id IS NULL OR sd.decision!='approved'
                       OR length(d.request_id)!=36
                       OR length(d.snapshot_signature)!=64 OR d.snapshot_signature GLOB '*[^0-9a-f]*'
                       OR length(d.class_id)!=32 OR d.class_id GLOB '*[^0-9A-F]*'
                       OR typeof(d.source_decision_sequence)!='integer' OR typeof(d.clipped_samples)!='integer'
                       OR typeof(d.latency_samples)!='integer'
                       OR d.source_decision_sequence<1 OR d.clipped_samples<0 OR d.clipped_samples>a.frames*2
                       OR d.latency_samples NOT BETWEEN 0 AND 480000 LIMIT 1''', (old_schema, old_schema)).fetchone()
                missing_derivation = db.execute('''SELECT 1 FROM generation_jobs AS j
                    LEFT JOIN vst3_derivations AS d ON d.artifact_id=j.result_id
                    WHERE j.status='succeeded' AND j.engine='vst3' AND d.artifact_id IS NULL LIMIT 1''').fetchone()
                if bad_derivation or missing_derivation:
                    raise BackupError('Původ VST3 kopie v databázi není platný.')
                if any(not _uuid(row[0]) for row in db.execute('SELECT request_id FROM vst3_derivations')):
                    raise BackupError('Identifikátor VST3 zpracování není platný.')
                chains = {}
                if not old_schema:
                    links = db.execute('''SELECT d.artifact_id,d.source_artifact_id,sj.engine FROM vst3_derivations d
                        JOIN music_artifacts src ON src.id=d.source_artifact_id
                        JOIN generation_jobs sj ON sj.id=src.job_id LIMIT ?''', (MAX_ASSETS + 1,)).fetchall()
                    if len(links) > MAX_ASSETS:
                        raise BackupError('Záloha obsahuje příliš mnoho VST3 kopií.')
                    parents = {identifier: (source, engine) for identifier, source, engine in links}
                    if len(parents) != len(links):
                        raise BackupError('Duplicitní původ VST3 kopie.')
                    for identifier in parents:
                        visited = set(); current = identifier; depth = 0
                        while current in parents:
                            if current in visited:
                                raise BackupError('Řetězec VST3 obsahuje cyklus.')
                            visited.add(current); depth += 1
                            if depth > MAX_EFFECTS:
                                raise BackupError('Řetězec VST3 obsahuje příliš mnoho efektů.')
                            source, engine = parents[current]
                            if engine == 'vst3' and source not in parents:
                                raise BackupError('Původ VST3 kopie v databázi není platný.')
                            current = source if engine == 'vst3' else None
                        chains[identifier] = depth
            if int(expected_schema[:4]) >= 32:
                pending = db.execute('''SELECT p.request_id,p.artifact_id,p.source_artifact_id,p.source_decision_sequence,
                    p.source_sha256,p.snapshot_signature,p.class_id,p.clipped_samples,p.latency_samples,p.output_sha256,
                    p.size_bytes,p.frames,src.sha256,sj.engine,sd.decision,d.artifact_id,d.source_artifact_id,
                    d.source_decision_sequence,d.snapshot_signature,d.class_id,a.sha256,a.size_bytes,a.frames
                    FROM vst3_publications AS p LEFT JOIN music_artifacts AS src ON src.id=p.source_artifact_id
                    LEFT JOIN generation_jobs AS sj ON sj.id=src.job_id
                    LEFT JOIN track_decisions AS sd ON sd.artifact_id=src.id AND sd.sequence=p.source_decision_sequence
                    LEFT JOIN vst3_derivations AS d ON d.request_id=p.request_id
                    LEFT JOIN music_artifacts AS a ON a.id=d.artifact_id LIMIT ?''', (MAX_ASSETS + 1,)).fetchall()
                if len(pending) > MAX_ASSETS:
                    raise BackupError('Záloha obsahuje příliš mnoho rozpracovaných VST3 kopií.')
                for item in pending:
                    (request_id, artifact_id, source_id, sequence, source_hash, signature, class_id, clipped,
                     latency, output_hash, size, frames, stored_source_hash, source_engine, approval,
                     committed_id, committed_source, committed_sequence, committed_signature, committed_class,
                     committed_hash, committed_size, committed_frames) = item
                    if (not all(_uuid(value) for value in (request_id, artifact_id, source_id)) or artifact_id == source_id
                            or type(sequence) is not int or sequence < 1 or source_hash != stored_source_hash
                            or source_engine is None or (source_engine == 'vst3' and (old_schema or source_id not in chains or chains[source_id] >= MAX_EFFECTS)) or approval != 'approved'
                            or not isinstance(signature,str) or not re.fullmatch('[0-9a-f]{64}', signature)
                            or not isinstance(class_id,str) or not re.fullmatch('[0-9A-F]{32}', class_id)
                            or not isinstance(output_hash,str) or not re.fullmatch('[0-9a-f]{64}', output_hash)
                            or type(frames) is not int or not 1 <= frames <= 48_000 * 600
                            or type(size) is not int or not 1 <= size <= 48_000 * 600 * 4 + 1024 * 1024
                            or type(clipped) is not int or not 0 <= clipped <= frames * 2
                            or type(latency) is not int or not 0 <= latency <= 480000):
                        raise BackupError('Rozpracované VST3 uložení není platné.')
                    if committed_id is not None and (committed_id,committed_source,committed_sequence,committed_signature,
                            committed_class,committed_hash,committed_size,committed_frames) != (
                            artifact_id,source_id,sequence,signature,class_id,output_hash,size,frames):
                        raise BackupError('Rozpracované VST3 uložení neodpovídá dokončené skladbě.')
            visuals = []
            if expected_schema in VISUAL_SCHEMAS:
                dangling_scene = db.execute('''SELECT 1 FROM visual_scenes AS s
                    LEFT JOIN visual_scene_revisions AS r ON r.scene_id=s.id AND r.sequence=s.current_revision
                    WHERE r.scene_id IS NULL LIMIT 1''').fetchone()
                if dangling_scene:
                    raise BackupError('Scéna odkazuje na chybějící verzi.')
                rows = db.execute('SELECT id, size_bytes, sha256 FROM visual_assets ORDER BY id LIMIT ?', (MAX_VISUALS + 1,)).fetchall()
                if len(rows) > MAX_VISUALS:
                    raise BackupError('Záloha obsahuje příliš mnoho vizuálních souborů.')
                for identifier, size, digest in rows:
                    if (not _uuid(identifier) or type(size) is not int or not 0 < size <= MAX_VISUAL_SIZE
                        or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)):
                        raise BackupError('Záznam vizuálního souboru v databázi není platný.')
                    visuals.append({'id': identifier, 'size': size, 'sha256': digest})
            return artifacts, visuals
    except (sqlite3.Error, OSError) as error:
        raise BackupError('Databázi nelze ověřit.') from error


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _copy_and_hash(source, destination, expected_size: int):
    digest = sha256()
    size = 0
    while block := source.read(BUFFER):
        size += len(block)
        if size > expected_size:
            raise BackupError('Soubor je větší než jeho záznam.')
        destination.write(block); digest.update(block)
    if size != expected_size:
        raise BackupError('Soubor je neúplný nebo změnil velikost.')
    return digest.hexdigest()


def _entry(name: str):
    item = zipfile.ZipInfo(name)
    item.compress_type = zipfile.ZIP_STORED
    item.external_attr = (stat.S_IFREG | 0o600) << 16
    return item


def _fsync_directory(path: Path):
    if sys.platform == 'win32':
        from newsrs.windows_files import flush_directory
        flush_directory(path)
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


def _require_space(directory: Path, needed: int):
    if shutil.disk_usage(directory).free < needed + DISK_RESERVE:
        raise BackupError('Pro bezpečné dokončení není v cílovém úložišti dost místa.')


def _music_filename(item: dict) -> str:
    return audio_name(item['id'], item.get('audio_format', 'wav'))


def _write_assets(output, source: Path, directory: str, extension: str | None, items: list[dict]):
    if not items:
        return
    def write_file(fd, item, filename):
        with os.fdopen(fd, 'rb') as src:
            before = os.fstat(src.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size != item['size']:
                raise BackupError('Soubor chybí nebo neodpovídá záznamu.')
            with output.open(_entry(directory + '/' + filename), 'w', force_zip64=True) as dst:
                digest = _copy_and_hash(src, dst, item['size'])
            if digest != item['sha256'] or _signature(before) != _signature(os.fstat(src.fileno())):
                raise BackupError('Soubor se změnil nebo neprošel kontrolou.')
    if sys.platform == 'win32':
        from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
        folder = source / directory
        with hold_directory_tree(source, folder):
            require_private_directory_acl(folder)
            for item in items:
                filename = _music_filename(item) if extension is None else item['id'] + extension
                write_file(open_existing_regular_file(folder / filename), item, filename)
        return
    dir_fd = os.open(source / directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(dir_fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise BackupError('Složka souborů není soukromá.')
        for item in items:
            filename = _music_filename(item) if extension is None else item['id'] + extension
            file_fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
            write_file(file_fd, item, filename)
    finally:
        os.close(dir_fd)


def create_backup(data_dir: Path, destination: Path, *, source_schema: str | None = None):
    return _create_backup_impl(data_dir, destination, source_schema=source_schema)


def _create_backup_impl(data_dir: Path, destination: Path, *, source_schema: str | None = None):
    """Create an archive with platform-specific path protections."""
    if sys.platform == 'win32':
        from newsrs.windows_files import hold_directory_tree, open_existing_regular_file
        source = data_dir.expanduser().absolute()
        output_directory = destination.expanduser().absolute().parent
        if not source.anchor or not output_directory.anchor:
            raise BackupError('Datovou složku nelze bezpečně otevřít.')
        try:
            with hold_directory_tree(Path(source.anchor), source), hold_directory_tree(Path(output_directory.anchor), output_directory):
                fd = open_existing_regular_file(source / 'newsrs.sqlite3', allow_writers=True)
                try:
                    return _create_backup_from_verified_source(source, destination, source_schema=source_schema)
                finally:
                    os.close(fd)
        except OSError as error:
            raise BackupError('Databázi nelze bezpečně otevřít pro zálohování.') from error
    return _create_backup_from_verified_source(data_dir, destination, source_schema=source_schema)


def _create_backup_from_verified_source(data_dir: Path, destination: Path, *, source_schema: str | None = None):
    source = data_dir.expanduser().resolve(strict=True)
    database = source / 'newsrs.sqlite3'
    schema = SCHEMA if source_schema is None else source_schema
    if schema not in RESTORE_SCHEMAS:
        raise BackupError('Verze databáze není pro zálohování podporována.')
    destination = destination.expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise BackupError('Cílový soubor již existuje; nebyl přepsán.')
    if not destination.parent.is_dir():
        raise BackupError('Cílová složka neexistuje.')
    with tempfile.TemporaryDirectory(prefix='.newsrs-backup-', dir=destination.parent) as temporary:
        work = Path(temporary)
        if sys.platform == 'win32':
            from newsrs.windows_files import create_private_directory, hold_directory_tree
            with hold_directory_tree(destination.parent, work):
                work = work / 'private'
                create_private_directory(work)
        db_snapshot = work / 'newsrs.sqlite3'
        try:
            backup_database(database, db_snapshot)
            if int(schema[:4]) >= 17:
                # Playback is a live, process-owned state and must never be
                # resurrected when an archive is restored elsewhere.
                with closing(sqlite3.connect(db_snapshot)) as db:
                    db.execute('PRAGMA secure_delete=ON')
                    db.execute('DELETE FROM playlist_playback_lease')
                    if int(schema[:4]) >= 74:
                        db.execute('DELETE FROM local_player_report')
                    if int(schema[:4]) >= 76:
                        db.execute('DELETE FROM idle_player_presence')
                    db.commit()
            db_size = db_snapshot.stat().st_size
            if not 0 < db_size <= MAX_DB:
                raise BackupError('Velikost databáze je mimo podporovaný rozsah.')
            artifacts, visuals = _db_info(db_snapshot, schema)
            total = db_size + sum(row['size'] for row in artifacts + visuals)
            if total > MAX_TOTAL:
                raise BackupError('Záloha překračuje podporovanou velikost.')
            _require_space(destination.parent, total)
            fd, name = tempfile.mkstemp(prefix='.newsrs-export-', suffix='.zip', dir=work)
            os.close(fd)
            archive = Path(name)
            with zipfile.ZipFile(archive, 'w', allowZip64=True) as output:
                with db_snapshot.open('rb') as src, output.open(_entry('newsrs.sqlite3'), 'w', force_zip64=True) as dst:
                    db_hash = _copy_and_hash(src, dst, db_size)
                _write_assets(output, source, 'music-artifacts', None, artifacts)
                _write_assets(output, source, 'visual-assets', '.bin', visuals)
                manifest = {'format': 'newsrs-backup-v1', 'schema': schema,
                    'created_at': datetime.now(timezone.utc).isoformat(), 'database': {'size': db_size, 'sha256': db_hash},
                    'artifacts': artifacts, 'visual_assets': visuals, 'excluded': ['system-keyring', 'models', 'runtimes', 'working-files']}
                raw = json.dumps(manifest, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                if len(raw) > MAX_MANIFEST:
                    raise BackupError('Soupis zálohy je příliš velký.')
                output.writestr(_entry('manifest.json'), raw)
            with archive.open('r+b' if sys.platform == 'win32' else 'rb') as stored:
                os.fsync(stored.fileno())
            try:
                os.link(archive, destination)
            except FileExistsError:
                raise BackupError('Cílový soubor již existuje; nebyl přepsán.') from None
            _fsync_directory(destination.parent)
            return {'artifacts': len(artifacts), 'visual_assets': len(visuals), 'bytes': destination.stat().st_size}
        except (OSError, sqlite3.Error, zipfile.BadZipFile) as error:
            raise BackupError('Zálohu nelze vytvořit nebo některý soubor chybí.') from error


def _validate_manifest(raw: bytes):
    try:
        def unique_pairs(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('duplicate key')
                result[key] = value
            return result
        manifest = json.loads(raw, object_pairs_hook=unique_pairs)
        if not isinstance(manifest, dict) or manifest.get('format') != 'newsrs-backup-v1' or manifest.get('schema') not in RESTORE_SCHEMAS:
            raise ValueError
        db = manifest['database']; artifacts = manifest['artifacts']
        visuals = manifest.get('visual_assets', [])
        if manifest['schema'] in VISUAL_SCHEMAS and 'visual_assets' not in manifest:
            raise ValueError
        if manifest['schema'] not in VISUAL_SCHEMAS and visuals:
            raise ValueError
        if not isinstance(db, dict) or type(db.get('size')) is not int or not 0 < db['size'] <= MAX_DB:
            raise ValueError
        if not isinstance(db.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', db['sha256']):
            raise ValueError
        if not isinstance(artifacts, list) or len(artifacts) > MAX_ASSETS:
            raise ValueError
        seen = set(); total = db['size']
        for item in artifacts:
            if (not isinstance(item, dict) or not _uuid(item.get('id')) or item['id'] in seen
                or type(item.get('size')) is not int or not 0 < item['size'] <= MAX_ASSET
                or not isinstance(item.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', item['sha256'])):
                raise ValueError
            if 'audio_format' in item and (int(manifest['schema'][:4]) < 124 or item['audio_format'] != 'flac'):
                raise ValueError
            seen.add(item['id']); total += item['size']
        if not isinstance(visuals, list) or len(visuals) > MAX_VISUALS:
            raise ValueError
        seen = set()
        for item in visuals:
            if (not isinstance(item, dict) or not _uuid(item.get('id')) or item['id'] in seen
                or type(item.get('size')) is not int or not 0 < item['size'] <= MAX_VISUAL_SIZE
                or not isinstance(item.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', item['sha256'])):
                raise ValueError
            seen.add(item['id']); total += item['size']
        if total > MAX_TOTAL: raise ValueError
        manifest['visual_assets'] = visuals
        return manifest
    except (ValueError, KeyError, TypeError, UnicodeError, RecursionError):
        raise BackupError('Soupis zálohy je neplatný nebo nepodporovaný.') from None


def _read_archive_file(archive: zipfile.ZipFile, name: str, destination: Path, expected_size: int, expected_hash: str, *, guard_root: Path | None = None):
    if sys.platform == 'win32':
        from newsrs.windows_files import create_new_regular_file, hold_directory_tree
        guard = hold_directory_tree(guard_root or destination.parent, destination.parent)
    else:
        guard = nullcontext()
    with guard:
        if sys.platform == 'win32':
            fd = create_new_regular_file(destination)
        else:
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as out, archive.open(name, 'r') as src:
            digest = _copy_and_hash(src, out, expected_size)
            out.flush(); os.fsync(out.fileno())
    if digest != expected_hash:
        raise BackupError('Kontrolní součet souboru v záloze nesouhlasí.')


def _upgrade_restored_database(path: Path, source_schema: str):
    if source_schema == SCHEMA:
        return
    if source_schema not in RESTORE_SCHEMAS:
        raise BackupError('Verze zálohy není podporovaná.')
    # Restore migrations run on an isolated, verified copy, with untrusted
    # schema disabled. The 0015 DDL is shared with the normal migration.
    with closing(sqlite3.connect(path)) as db:
        db.create_function('newsrs_casefold', 1, lambda value: value.casefold() if value else '', deterministic=True)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT version_num FROM alembic_version').fetchall() != [(source_schema,)]:
            raise BackupError('Verze databáze neodpovídá soupisu zálohy.')
        version = int(source_schema[:4])
        if version < 14:
            db.execute("ALTER TABLE lyric_generations ADD COLUMN provider VARCHAR(16) NOT NULL DEFAULT 'local' "
                       "CONSTRAINT ck_lyric_generations_provider CHECK (provider IN ('local', 'openai', 'anthropic'))")
        if version < 15:
            for statement in STREAM_SCHEMA:
                db.execute(statement)
        for statement in VISUAL_SCHEMA if version < 16 else ():
            db.execute(statement)
        for statement in PLAYBACK_SCHEMA if version < 17 else ():
            db.execute(statement)
        for statement in PLAYBACK_REPORT_SCHEMA if version < 18 else ():
            db.execute(statement)
        for statement in VISUAL_TRANSITION_SCHEMA if version < 19 else ():
            db.execute(statement)
        for statement in LYRIC_SOURCES_SCHEMA if version < 20 else ():
            db.execute(statement)
        for statement in PLUGIN_GENERATION_SCHEMA if version < 21 else ():
            db.execute(statement)
        for statement in VISUAL_OVERLAY_SCHEMA if version < 22 else ():
            db.execute(statement)
        if version < 23:
            db.execute(FEED_CONFLICT_SCHEMA)
        for statement in FEED_CONFLICT_RECORD_SCHEMA if version < 24 else ():
            db.execute(statement)
        for statement in JOB_RETRY_SCHEMA if version < 25 else ():
            db.execute(statement)
        for statement in FEED_ASSIGNMENT_SCHEMA if version < 26 else ():
            db.execute(statement)
        if version < 28:
            db.execute(PLAYLIST_RULES_SCHEMA)
        for statement in PLAYBACK_HISTORY_SCHEMA if version < 29 else ():
            db.execute(statement)
        for statement in PLAYLIST_AUTOFILL_SCHEMA if version < 30 else ():
            db.execute(statement)
        if version < 31:
            db.execute(VST3_DERIVATION_SCHEMA)
        if version < 32:
            db.execute(VST3_PUBLICATION_SCHEMA)
        for statement in VISUAL_TEXT_LAYER_SCHEMA if version < 33 else ():
            db.execute(statement)
        for statement in VST3_PARAMETER_SCHEMA if version < 34 else ():
            db.execute(statement)
        for statement in VST3_TAIL_SCHEMA if version < 35 else ():
            db.execute(statement)
        for statement in VST3_SETTINGS_SCHEMA if version < 36 else ():
            db.execute(statement)
        for statement in SELECTION_SCHEMA if version < 37 else ():
            db.execute(statement)
        for statement in AGENT_ARTICLE_SCHEMA if version < 38 else ():
            db.execute(statement)
        for statement in AGENT_PLAYLIST_SCHEMA if version < 40 else ():
            db.execute(statement)
        for statement in ACCESS_EVENT_SCHEMA if version < 41 else ():
            db.execute(statement)
        if version < 42:
            db.execute(ALERT_THRESHOLD_SCHEMA)
        if version < 43:
            db.execute(YUE_DURATION_SCHEMA)
        for statement in ALERT_HISTORY_SCHEMA if version < 44 else ():
            db.execute(statement)
        for statement in AGENT_LYRIC_SCHEMA if version < 45 else ():
            db.execute(statement)
        for statement in AGENT_JOB_SCHEMA if version < 46 else ():
            db.execute(statement)
        for statement in AGENT_TRACK_SCHEMA if version < 47 else ():
            db.execute(statement)
        for statement in OBS_ALERT_SCHEMA if version < 48 else ():
            db.execute(statement)
        for statement in AGENT_SCENE_SCHEMA if version < 49 else ():
            db.execute(statement)
        for statement in LIVE_ALERT_SCHEMA if version < 50 else ():
            db.execute(statement)
        for statement in MUSIC_STYLE_SCHEMA if version < 51 else ():
            db.execute(statement)
        for statement in OBS_METRICS_SCHEMA if version < 52 else ():
            db.execute(statement)
        for statement in CREATION_SET_SCHEMA if version < 53 else ():
            db.execute(statement)
        for statement in AGENT_MODEL_REMOVAL_SCHEMA if version < 93 else ():
            db.execute(statement)
        for statement in AGENT_SESSIONS_SCHEMA if version < 94 else ():
            db.execute(statement)
        for statement in AGENT_PROVIDER_CHANGES_SCHEMA if version < 95 else ():
            db.execute(statement)
        for statement in AGENT_MANUAL_TRANSFER_CANCEL_SCHEMA if version < 96 else ():
            db.execute(statement)
        for statement in AGENT_MODEL_PARTIAL_DISCARD_SCHEMA if version < 97 else ():
            db.execute(statement)
        for statement in CREATION_SET_IMPORT_SCHEMA if version < 101 else ():
            db.execute(statement)
        for statement in AGENT_LIBRARY_CREATION_SCHEMA if version < 102 else ():
            db.execute(statement)
        for statement in AGENT_SCENE_LIBRARY_SCHEMA if version < 103 else ():
            db.execute(statement)
        for statement in AGENT_PROMPT_CREATION_SCHEMA if version < 106 else ():
            db.execute(statement)
        for statement in AGENT_JOB_CANCELLATION_SCHEMA if version < 107 else ():
            db.execute(statement)
        for statement in AGENT_OBS_VST_CONTROL_SCHEMA if version < 108 else ():
            db.execute(statement)
        for statement in AGENT_OBS_VST_DIALOG_SCHEMA if version < 109 else ():
            db.execute(statement)
        for statement in AGENT_PROMPT_EDIT_SCHEMA if version < 113 else ():
            db.execute(statement)
        for statement in AGENT_BACKUP_CLEANUP_SCHEMA if version < 114 else ():
            db.execute(statement)
        for statement in AGENT_BACKUP_UPLOAD_SCHEMA if version < 115 else ():
            db.execute(statement)
        if version < 118:
            db.execute(SONG_WIZARD_SCHEMA)
        for statement in LOCAL_LYRIC_RECEIPT_SCHEMA if version < 117 else ():
            db.execute(statement)
        for statement in AGENT_WORK_LINK_CLEANUP_SCHEMA if version < 116 else ():
            db.execute(statement)
        for statement in AGENT_LIBRARY_EDIT_SCHEMA if version < 112 else ():
            db.execute(statement)
        for statement in AGENT_OBS_SCENE_CREATE_SCHEMA if version < 110 else ():
            db.execute(statement)
        for statement in AGENT_STREAM_EDIT_SCHEMA if version < 105 else ():
            db.execute(statement)
        for statement in AGENT_LYRIC_EDIT_SCHEMA if version < 104 else ():
            db.execute(statement)
        for statement in AGENT_VST3_LIVE_CHECK_SCHEMA if version < 100 else ():
            db.execute(statement)
        for statement in AGENT_VST3_SNAPSHOT_DELETE_SCHEMA if version < 99 else ():
            db.execute(statement)
        for statement in AGENT_ENGINE_IMPORT_SCHEMA if version < 98 else ():
            db.execute(statement)
        for statement in AGENT_VISUAL_CONTROL_SCHEMA if version < 92 else ():
            db.execute(statement)
        for statement in AGENT_MODEL_LICENSE_SCHEMA if version < 91 else ():
            db.execute(statement)
        for statement in AGENT_BACKUP_RESTORE_SCHEMA if version < 90 else ():
            db.execute(statement)
        for statement in AGENT_BACKUP_VERIFY_SCHEMA if version < 89 else ():
            db.execute(statement)
        for statement in AGENT_BACKUP_CREATE_SCHEMA if version < 88 else ():
            db.execute(statement)
        for statement in AGENT_VST3_PREVIEW_SCHEMA if version < 87 else ():
            db.execute(statement)
        for statement in AGENT_VST3_RECOVERY_SCHEMA if version < 86 else ():
            db.execute(statement)
        for statement in AGENT_VST3_RENDER_SCHEMA if version < 85 else ():
            db.execute(statement)
        for statement in AGENT_VST3_SCAN_SCHEMA if version < 84 else ():
            db.execute(statement)
        for statement in AGENT_VST3_SETTINGS_SCHEMA if version < 83 else ():
            db.execute(statement)
        for statement in AGENT_VISUAL_DELETE_SCHEMA if version < 82 else ():
            db.execute(statement)
        for statement in AGENT_VISUAL_IMPORT_SCHEMA if version < 81 else ():
            db.execute(statement)
        for statement in AGENT_MUSIC_START_SCHEMA if version < 80 else ():
            db.execute(statement)
        for statement in AGENT_MODEL_VERIFY_SCHEMA if version < 79 else ():
            db.execute(statement)
        for statement in AGENT_MODEL_SELECTION_SCHEMA if version < 78 else ():
            db.execute(statement)
        for statement in AGENT_HLS_CONTROL_SCHEMA if version < 77 else ():
            db.execute(statement)
        for statement in AGENT_LOCAL_START_SCHEMA if version < 76 else ():
            db.execute(statement)
        for statement in AGENT_LOCAL_CONTROL_SCHEMA if version < 75 else ():
            db.execute(statement)
        for statement in LOCAL_PLAYER_REPORT_SCHEMA if version < 74 else ():
            db.execute(statement)
        if version < 111:
            db.execute('ALTER TABLE local_player_report ADD COLUMN buffering INTEGER CHECK (buffering IS NULL OR buffering IN (0,1))')
        for statement in AGENT_FEED_CONFLICT_SCHEMA if version < 73 else ():
            db.execute(statement)
        for statement in AGENT_OPML_SCHEMA if version < 72 else ():
            db.execute(statement)
        for statement in AGENT_FEED_DELETE_SCHEMA if version < 71 else ():
            db.execute(statement)
        for statement in AGENT_FEED_REFRESH_SCHEMA if version < 70 else ():
            db.execute(statement)
        for statement in GPU_METRIC_SCHEMA if version < 69 else ():
            db.execute(statement)
        for statement in AGENT_PROMPT_TRANSFER_SCHEMA if version < 68 else ():
            db.execute(statement)
        for statement in AGENT_FEED_RULE_SCHEMA if version < 67 else ():
            db.execute(statement)
        for statement in AGENT_FEED_UPDATE_SCHEMA if version < 66 else ():
            db.execute(statement)
        for statement in AGENT_FEED_CREATE_SCHEMA if version < 65 else ():
            db.execute(statement)
        for statement in AGENT_ALERT_SETTINGS_SCHEMA if version < 64 else ():
            db.execute(statement)
        for statement in AGENT_OBS_SYNC_SCHEMA if version < 63 else ():
            db.execute(statement)
        for statement in AGENT_SCENE_CONTROL_SCHEMA if version < 62 else ():
            db.execute(statement)
        for statement in AGENT_STREAM_CONTROL_SCHEMA if version < 61 else ():
            db.execute(statement)
        for statement in AGENT_OBS_VIDEO_REVIEW_SCHEMA if version < 60 else ():
            db.execute(statement)
        for statement in AGENT_LYRIC_REVIEW_SCHEMA if version < 59 else ():
            db.execute(statement)
        for statement in AGENT_PLAYLIST_CHANGES_SCHEMA if version < 58 else ():
            db.execute(statement)
        for statement in AGENT_ARTICLE_REVIEW_SCHEMA if version < 57 else ():
            db.execute(statement)
        for statement in AGENT_PROMPT_METADATA_SCHEMA if version < 56 else ():
            db.execute(statement)
        for statement in AGENT_PLAYLIST_RULE_SCHEMA if version < 55 else ():
            db.execute(statement)
        for statement in AGENT_REVIEW_SCHEMA if version < 54 else ():
            db.execute(statement)
        if version < 119:
            rebuild_duration_constraint(db.execute)
        if version < 120:
            ensure_deletion_columns(db.execute, CATALOG_DELETION_TABLES, CATALOG_DELETION_SCHEMA)
        if version < 121:
            ensure_deletion_columns(db.execute, LIBRARY_TABLES, LIBRARY_STATEMENTS)
        if version < 122:
            ensure_track_purge_column(db.execute)
        if version < 124:
            ensure_audio_format_columns(db.execute)
        if version < 125 and not any(row[1] == 'image_url' for row in db.execute('PRAGMA table_info(articles)')):
            db.execute('ALTER TABLE articles ADD COLUMN image_url VARCHAR(2048)')
            db.execute('UPDATE feeds SET etag = NULL, last_modified = NULL')
        db.execute('UPDATE alembic_version SET version_num=?', (SCHEMA,))
        db.commit()


def _interrupt_restored_work(path: Path):
    now = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE song_wizard_runs SET claim=NULL, available_at=0, error='Po obnovení zálohy potvrďte pokračování.' WHERE stage!='queued'")
        jobs = db.execute("SELECT id, status, attempt FROM generation_jobs WHERE status IN ('queued','running','cancel_requested')").fetchall()
        for job_id, old_status, attempt in jobs:
            code = 'cancel_unconfirmed' if old_status == 'cancel_requested' else 'restore_interrupted'
            db.execute("UPDATE generation_jobs SET status='interrupted', lease_token=NULL, lease_until=NULL, failure_code=?, updated_at=? WHERE id=?", (code, now, job_id))
            sequence = db.execute('SELECT COALESCE(MAX(sequence), 0) + 1 FROM generation_job_events WHERE job_id=?', (job_id,)).fetchone()[0]
            db.execute('INSERT INTO generation_job_events (id, job_id, sequence, event, attempt, created_at) VALUES (?, ?, ?, ?, ?, ?)',
                       (str(uuid4()), job_id, sequence, 'restored_interrupted', attempt, now))
        lyric_requests = db.execute("UPDATE lyric_generations SET status='interrupted', failure_code='restore_interrupted', updated_at=? WHERE status='running'", (now,)).rowcount
        # Restored copies must not replay externally acting agent approvals or
        # present an interrupted request as still running in the new process.
        from newsrs.alert_history import timestamp
        stamp = timestamp(now)
        db.execute("UPDATE agent_obs_scene_create_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (stamp,))
        db.execute("UPDATE agent_obs_scene_create_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='running'", (stamp,))
        db.execute("UPDATE agent_obs_vst_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (stamp,))
        db.execute("UPDATE agent_obs_vst_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='running'", (stamp,))
        db.execute("UPDATE agent_feed_refresh_requests SET status='expired',resolved_at=? WHERE status IN ('pending','approved')", (stamp,))
        db.execute("UPDATE agent_feed_refresh_requests SET status='uncertain',resolved_at=? WHERE status='running'", (stamp,))
        db.execute('UPDATE feeds SET refresh_lease_token=NULL, refresh_lease_until=NULL WHERE refresh_lease_token IS NOT NULL OR refresh_lease_until IS NOT NULL')
        db.execute('DELETE FROM playlist_playback_lease')
        db.execute('DELETE FROM local_player_report')
        db.execute('DELETE FROM idle_player_presence')
        import time
        db.execute("UPDATE agent_model_selection_requests SET status='rejected',resolved_at=? WHERE status='pending'",(stamp,))
        db.execute("UPDATE agent_vst3_preview_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (time.time(),))
        db.execute("UPDATE agent_vst3_preview_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='running'", (time.time(),))
        db.execute("UPDATE agent_vst3_preview_requests SET status='expired',cleanup_status='pending' WHERE status='ready'")
        db.execute("UPDATE agent_vst3_recovery_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (time.time(),))
        db.execute("UPDATE agent_vst3_recovery_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='running'", (time.time(),))
        db.execute("UPDATE agent_vst3_render_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (time.time(),))
        db.execute("UPDATE agent_vst3_render_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='running'", (time.time(),))
        db.execute("UPDATE agent_vst3_scan_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (time.time(),))
        db.execute("UPDATE agent_vst3_scan_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='running'", (time.time(),))
        db.execute("UPDATE agent_visual_delete_requests SET status='rejected',resolved_at=? WHERE status='pending'", (now,))
        db.execute("UPDATE agent_visual_delete_requests SET status='uncertain',resolved_at=? WHERE status='removing'", (now,))
        db.execute("UPDATE agent_backup_cleanup_requests SET status='rejected',resolved_at=MAX(?,created_at) WHERE status='pending'", (now,))
        db.execute("UPDATE agent_backup_cleanup_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='removing'", (now,))
        db.execute("UPDATE agent_backup_uploads SET status='expired',updated_at=MAX(?,updated_at) WHERE status='receiving'", (now,))
        db.execute("UPDATE agent_backup_uploads SET status='uncertain',updated_at=MAX(?,updated_at) WHERE status IN ('publishing','cancelling')", (now,))
        db.execute("UPDATE agent_work_link_cleanup_requests SET status='rejected',resolved_at=MAX(?,created_at) WHERE status='pending'", (now,))
        db.execute("UPDATE agent_work_link_cleanup_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='removing'", (now,))
        db.execute("UPDATE agent_visual_imports SET status='expired',updated_at=? WHERE status='receiving'", (now,))
        restored_at=time.time()
        db.execute("UPDATE agent_vst3_live_check_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_vst3_live_check_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='running'", (restored_at,))
        db.execute("UPDATE agent_vst3_snapshot_delete_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_vst3_snapshot_delete_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status IN ('executing','applying')", (restored_at,))
        db.execute("UPDATE agent_engine_import_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_engine_import_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status IN ('executing','applying')", (restored_at,))
        db.execute("UPDATE agent_model_partial_discard_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_model_partial_discard_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status IN ('executing','applying')", (restored_at,))
        db.execute("UPDATE agent_manual_transfer_cancel_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_manual_transfer_cancel_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status IN ('executing','applying')", (restored_at,))
        db.execute("UPDATE agent_provider_change_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_provider_change_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status IN ('executing','applying')", (restored_at,))
        db.execute("UPDATE agent_session_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_session_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status='executing'", (restored_at,))
        # A restored snapshot is never evidence of the live process or sessions.
        db.execute("UPDATE agent_session_requests SET status='uncertain',output_json=NULL,resolved_at=MAX(?,started_at) WHERE status='completed' AND json_extract(input_json,'$.action')='observe'", (restored_at,))
        db.execute("UPDATE agent_model_removal_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_model_removal_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status IN ('running','executing')", (restored_at,))
        db.execute("UPDATE agent_visual_control_requests SET status='expired',resolved_at=MAX(?,created_at) WHERE status IN ('pending','approved')", (restored_at,))
        db.execute("UPDATE agent_visual_control_requests SET status='uncertain',resolved_at=MAX(?,started_at) WHERE status IN ('running','executing')", (restored_at,))
        db.execute("UPDATE agent_model_license_requests SET status='rejected',resolved_at=MAX(?,created_at) WHERE status='pending'", (restored_at,))
        db.execute("UPDATE agent_backup_restores SET status='uncertain',finished_at=MAX(?,started_at) WHERE status='running'", (restored_at,))
        db.execute("UPDATE agent_backup_verifications SET status='uncertain',finished_at=MAX(?,started_at) WHERE status='running'", (restored_at,))
        db.execute("UPDATE agent_backup_creations SET status='uncertain',finished_at=MAX(?,started_at) WHERE status='running'", (restored_at,))
        db.execute("UPDATE agent_music_start_requests SET status='expired',resolved_at=? WHERE status IN ('pending','approved')",(restored_at,))
        db.execute("UPDATE agent_music_start_requests SET status='uncertain',resolved_at=? WHERE status='dispatching'",(restored_at,))
        # Model files are not in this archive, so the restored copy cannot
        # assert that a formerly verified file set is still present.
        db.execute("UPDATE agent_model_verify_requests SET status='uncertain',finished_at=? WHERE status IN ('running','verified')",(restored_at,))
        db.execute("UPDATE agent_hls_control_requests SET status='expired',resolved_at=? WHERE status IN ('pending','approved')",(restored_at,))
        db.execute("UPDATE agent_hls_control_requests SET status='uncertain',resolved_at=? WHERE status IN ('running','executing')",(restored_at,))
        db.execute("UPDATE agent_local_control_requests SET status='expired',resolved_at=? WHERE status IN ('pending','ready')",(restored_at,))
        db.execute("UPDATE agent_local_control_requests SET status='uncertain',resolved_at=?,claim_hash=NULL WHERE status='delivered'",(restored_at,))
        db.execute("UPDATE agent_local_start_requests SET status='expired',resolved_at=? WHERE status IN ('pending','ready')",(restored_at,))
        db.execute("UPDATE agent_local_start_requests SET status='uncertain',resolved_at=?,claim_hash=NULL WHERE status='delivered'",(restored_at,))
        db.commit()
    # Windows FlushFileBuffers requires a handle opened for writing.
    with path.open('r+b' if sys.platform == 'win32' else 'rb') as file:
        os.fsync(file.fileno())
    return {'music_jobs_interrupted': len(jobs), 'lyric_requests_interrupted': lyric_requests}


def _rename_noreplace(source: Path, destination: Path):
    if sys.platform == 'win32':
        # No REPLACE_EXISTING or COPY_ALLOWED: preserve an existing target and
        # require a same-volume move. WRITE_THROUGH is not a guarantee against
        # every crash or power failure.
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        rename = kernel.MoveFileExW
        rename.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        rename.restype = ctypes.c_int
        if not rename(str(source), str(destination), 0x8):
            if ctypes.get_last_error() in (80, 183):
                raise BackupError('Cílová složka již existuje; nebyla změněna.')
            raise BackupError('Obnovenou složku nelze bezpečně zveřejnit.')
        return
    if not sys.platform.startswith('linux'):
        raise BackupError('Bezpečná obnova do nové složky není na tomto systému podporována.')
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
    except (AttributeError, OSError):
        raise BackupError('Tento systém nepodporuje bezpečné vytvoření cílové složky.') from None
    if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1) != 0:
        code = ctypes.get_errno()
        if code in (errno.EEXIST, errno.ENOTEMPTY):
            raise BackupError('Cílová složka již existuje; nebyla změněna.')
        raise BackupError('Obnovenou složku nelze bezpečně zveřejnit.')


@contextmanager
def _restore_input(archive_path: Path, source_fd: int | None):
    if sys.platform == 'win32':
        if source_fd is not None:
            raise BackupError('Použití existujícího deskriptoru zálohy zatím není na Windows podporováno.')
        from newsrs.windows_files import hold_directory, open_existing_regular_file
        path = archive_path.expanduser().absolute()
        with hold_directory(path.parent):
            fd = open_existing_regular_file(path)
            with os.fdopen(fd, 'rb') as input_file:
                yield input_file
    else:
        fd = os.open(archive_path.expanduser(), os.O_RDONLY | os.O_NOFOLLOW) if source_fd is None else os.dup(source_fd)
        with os.fdopen(fd, 'rb') as input_file:
            yield input_file


def restore_backup(archive_path: Path, destination: Path, *, source_fd: int | None = None):
    if sys.platform == 'win32':
        from newsrs.windows_files import hold_directory_tree
        source_parent = archive_path.expanduser().absolute().parent
        target_parent = destination.expanduser().absolute().parent
        try:
            with hold_directory_tree(Path(source_parent.anchor), source_parent), hold_directory_tree(Path(target_parent.anchor), target_parent):
                return _restore_backup_impl(archive_path, destination, source_fd=source_fd)
        except OSError as error:
            raise BackupError('Cestu k záloze nebo obnoveným datům nelze bezpečně otevřít.') from error
    return _restore_backup_impl(archive_path, destination, source_fd=source_fd)


def _restore_backup_impl(archive_path: Path, destination: Path, *, source_fd: int | None = None):
    """Restore into a new directory after validating the archive."""
    destination = destination.expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise BackupError('Cílová složka již existuje; nebyla změněna.')
    if not destination.parent.is_dir():
        raise BackupError('Nadřazená složka pro obnovu neexistuje.')
    try:
        with _restore_input(archive_path, source_fd) as input_file:
            before = os.fstat(input_file.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_TOTAL + MAX_MANIFEST + 128 * 1024**2:
                raise BackupError('Soubor zálohy není podporovaný.')
            with zipfile.ZipFile(input_file, 'r') as archive:
                entries = archive.infolist()
                names = [entry.filename for entry in entries]
                if (len(names) != len(set(names)) or len(names) > MAX_ASSETS + MAX_VISUALS + 2 or 'manifest.json' not in names
                    or any(entry.is_dir() or entry.flag_bits & 1 or entry.compress_type != zipfile.ZIP_STORED
                           or entry.file_size != entry.compress_size for entry in entries)):
                    raise BackupError('Záloha obsahuje nepovolené nebo duplicitní položky.')
                info = archive.getinfo('manifest.json')
                if info.file_size > MAX_MANIFEST:
                    raise BackupError('Soupis zálohy je příliš velký.')
                manifest = _validate_manifest(archive.read(info))
                expected = ({'manifest.json', 'newsrs.sqlite3'} | {'music-artifacts/' + _music_filename(row) for row in manifest['artifacts']}
                            | {'visual-assets/' + row['id'] + '.bin' for row in manifest['visual_assets']})
                if set(names) != expected:
                    raise BackupError('Soubory v záloze neodpovídají soupisu.')
                if archive.getinfo('newsrs.sqlite3').file_size != manifest['database']['size']:
                    raise BackupError('Velikost databáze v záloze nesouhlasí.')
                for item in manifest['artifacts']:
                    if archive.getinfo('music-artifacts/' + _music_filename(item)).file_size != item['size']:
                        raise BackupError('Velikost skladby v záloze nesouhlasí.')
                for item in manifest['visual_assets']:
                    if archive.getinfo('visual-assets/' + item['id'] + '.bin').file_size != item['size']:
                        raise BackupError('Velikost vizuálního souboru v záloze nesouhlasí.')
                _require_space(destination.parent, manifest['database']['size'] + sum(item['size'] for item in manifest['artifacts'] + manifest['visual_assets']))
                with tempfile.TemporaryDirectory(prefix='.newsrs-restore-', dir=destination.parent) as temporary:
                    payload = Path(temporary) / 'restored'
                    if sys.platform == 'win32':
                        from newsrs.windows_files import create_private_directory, hold_directory_tree
                        with hold_directory_tree(destination.parent, Path(temporary)):
                            create_private_directory(payload)
                    else:
                        payload.mkdir(mode=0o700)
                    database = payload / 'newsrs.sqlite3'
                    _read_archive_file(archive, 'newsrs.sqlite3', database, manifest['database']['size'], manifest['database']['sha256'], guard_root=destination.parent)
                    actual_artifacts, actual_visuals = _db_info(database, manifest['schema'])
                    if (actual_artifacts != sorted(manifest['artifacts'], key=lambda item: item['id']) or
                        actual_visuals != sorted(manifest['visual_assets'], key=lambda item: item['id'])):
                        raise BackupError('Soupis souborů neodpovídá databázi.')
                    assets = payload / 'music-artifacts'
                    visuals = payload / 'visual-assets'
                    if sys.platform == 'win32':
                        with hold_directory_tree(destination.parent, payload):
                            create_private_directory(assets)
                            create_private_directory(visuals)
                    else:
                        assets.mkdir(mode=0o700)
                        visuals.mkdir(mode=0o700)
                    for item in manifest['artifacts']:
                        name = _music_filename(item)
                        _read_archive_file(archive, 'music-artifacts/' + name, assets / name, item['size'], item['sha256'], guard_root=destination.parent)
                    for item in manifest['visual_assets']:
                        name = item['id'] + '.bin'
                        _read_archive_file(archive, 'visual-assets/' + name, visuals / name, item['size'], item['sha256'], guard_root=destination.parent)
                    if _signature(before) != _signature(os.fstat(input_file.fileno())):
                        raise BackupError('Soubor zálohy se během obnovy změnil.')
                    _upgrade_restored_database(database, manifest['schema'])
                    outcome = _interrupt_restored_work(database)
                    _db_info(database)
                    _fsync_directory(assets); _fsync_directory(visuals); _fsync_directory(payload)
                    _rename_noreplace(payload, destination)
                    _fsync_directory(destination.parent)
                    return {'artifacts': len(manifest['artifacts']), 'visual_assets': len(manifest['visual_assets']), **outcome}
    except (OSError, sqlite3.Error, zipfile.BadZipFile, RuntimeError, KeyError) as error:
        raise BackupError('Zálohu nelze bezpečně obnovit.') from error


def main():
    parser = argparse.ArgumentParser(description='Lokální záloha nebo oddělená obnova NewsRS')
    subparsers = parser.add_subparsers(dest='action', required=True)
    create = subparsers.add_parser('create', help='vytvořit nový soubor zálohy')
    create.add_argument('archive', type=Path)
    restore = subparsers.add_parser('restore', help='obnovit do dosud neexistující složky')
    restore.add_argument('archive', type=Path); restore.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'create':
            result = create_backup(default_database_path().parent, args.archive)
            print(f"Záloha vytvořena. Skladby: {result['artifacts']}; velikost: {result['bytes']} B.")
        else:
            result = restore_backup(args.archive, args.destination)
            print(f"Obnoveno mimo původní data. Skladby: {result['artifacts']}; přerušené hudební úlohy: {result['music_jobs_interrupted']}; přerušené textové požadavky: {result['lyric_requests_interrupted']}.")
    except BackupError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
