"""Shared DDL for the transient playlist playback lease."""
STATEMENTS = (
    '''CREATE TABLE playlist_playback_lease (
        id INTEGER NOT NULL PRIMARY KEY CHECK (id = 1),
        token_hash VARCHAR(64) NOT NULL CHECK (length(token_hash) = 64),
        expires_unix FLOAT NOT NULL CHECK (expires_unix > 0)
    )''',
)
