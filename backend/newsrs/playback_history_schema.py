"""Shared DDL for persistent reports of browser playlist playback."""
STATEMENTS = (
    '''CREATE TABLE playlist_playback_events (
        id VARCHAR(36) NOT NULL PRIMARY KEY CHECK (length(id) = 36),
        entry_id VARCHAR(36) NOT NULL CHECK (length(entry_id) = 36),
        artifact_id VARCHAR(36) NOT NULL,
        created_at VARCHAR(32) NOT NULL,
        FOREIGN KEY (artifact_id) REFERENCES music_artifacts(id) ON DELETE RESTRICT
    )''',
    'CREATE INDEX ix_playlist_playback_events_created ON playlist_playback_events (created_at, id)',
)
