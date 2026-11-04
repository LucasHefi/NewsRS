"""Provenance for playlist events made through the scoped agent API."""
STATEMENTS = (
    """CREATE TABLE playlist_agent_events (
        event_id VARCHAR(36) NOT NULL PRIMARY KEY,
        FOREIGN KEY (event_id) REFERENCES playlist_events(id) ON DELETE RESTRICT
    )""",
)
