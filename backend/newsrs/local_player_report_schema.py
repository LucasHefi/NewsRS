"""Ephemeral state of the browser that holds the local playback lease."""
STATEMENTS=(
    """CREATE TABLE local_player_report (
        id INTEGER PRIMARY KEY CHECK(id=1), token_hash TEXT NOT NULL,
        player_id TEXT NOT NULL, phase TEXT NOT NULL CHECK(phase IN ('playing','paused')),
        entry_id TEXT NOT NULL, transition INTEGER NOT NULL CHECK(transition BETWEEN 0 AND 2147483647),
        position_seconds REAL, duration_seconds REAL, reported_at REAL NOT NULL
    )""",
)
