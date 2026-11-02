"""Shared DDL for ephemeral, player-reported playback information."""
STATEMENTS = (
    'ALTER TABLE playlist_playback_lease ADD COLUMN reported_entry_id VARCHAR(36) '
    'CHECK (reported_entry_id IS NULL OR length(reported_entry_id) = 36)',
    'ALTER TABLE playlist_playback_lease ADD COLUMN reported_at FLOAT '
    'CHECK (reported_at IS NULL OR reported_at > 0)',
)
