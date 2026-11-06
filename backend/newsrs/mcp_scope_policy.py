"""Optional, fail-closed tool allowlist for the local stdio MCP process.

This is not remote authentication. The separate agent API tokens are still
required, and another process with those credentials is not constrained here.
"""

import os

TOOL_SCOPES = {
    'list_feeds': 'NEWS', 'list_articles': 'NEWS', 'get_article_decision_context': 'NEWS',
    'decide_article': 'NEWS_WRITE',
    'list_prompts': 'PROMPTS', 'get_prompt': 'PROMPTS', 'list_prompt_revisions': 'PROMPTS',
    'list_lyrics': 'LYRICS', 'get_lyric': 'LYRICS', 'list_lyric_revisions': 'LYRICS',
    'create_lyric_draft': 'LYRICS_WRITE', 'edit_lyric_draft': 'LYRICS_WRITE',
    'list_jobs': 'JOBS', 'get_job': 'JOBS', 'get_job_control_context': 'JOBS',
    'enqueue_music_job': 'JOBS_WRITE', 'retry_music_job': 'JOBS_WRITE', 'cancel_music_job': 'JOBS_CANCEL',
    'list_tracks': 'TRACKS', 'get_track_decision_context': 'TRACKS', 'decide_track': 'TRACKS_WRITE',
    'track_audio_read_chunk': 'TRACK_AUDIO',
    'list_scenes': 'SCENES', 'get_scene': 'SCENES', 'list_scene_revisions': 'SCENES', 'get_scene_revision': 'SCENES',
    'create_scene': 'SCENES_WRITE', 'update_scene': 'SCENES_WRITE',
    'list_stream_capabilities': 'STREAM_SETTINGS', 'list_stream_profiles': 'STREAM_SETTINGS',
    'get_stream_profile': 'STREAM_SETTINGS', 'validate_stream_profile': 'STREAM_SETTINGS',
    'create_stream_profile': 'STREAM_SETTINGS_WRITE', 'update_stream_profile': 'STREAM_SETTINGS_WRITE',
    'preview_stream_profile_apply': 'OBS_VIDEO_PREVIEW', 'apply_stream_profile': 'OBS_VIDEO_WRITE',
    'playlist_list': 'PLAYLIST', 'playlist_add': 'PLAYLIST_WRITE', 'playlist_remove': 'PLAYLIST_WRITE',
    'playlist_reorder': 'PLAYLIST_WRITE', 'audio_read_chunk': 'AUDIO',
}
SCOPES = frozenset(TOOL_SCOPES.values())


def allowed_scopes() -> frozenset[str] | None:
    """None preserves the existing unrestricted local tool catalogue."""
    raw = os.environ.get('NEWSRS_MCP_ALLOWED_SCOPES')
    if raw is None:
        return None
    if not raw:
        return frozenset()
    pieces = raw.split(',')
    if any(not item or item != item.strip() or item not in SCOPES for item in pieces) or len(set(pieces)) != len(pieces):
        raise ValueError('Neplatné nastavení oprávnění místního MCP.')
    return frozenset(pieces)


def tool_allowed(name: str, scopes: frozenset[str] | None) -> bool:
    # Even unrestricted mode must not admit newly added, unclassified tools.
    scope = TOOL_SCOPES.get(name)
    return scope is not None and (scopes is None or scope in scopes)
