"""Durable user-reviewed agent edits to playlist entries."""
STATEMENTS=(
    '''CREATE TABLE agent_playlist_entry_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_playlist_entry_requests (
        id TEXT PRIMARY KEY, action TEXT NOT NULL CHECK(action IN ('add','remove','reorder')),
        expected_revision INTEGER NOT NULL CHECK(expected_revision BETWEEN 0 AND 2147483646),
        payload_json TEXT NOT NULL CHECK(length(payload_json)<=45000),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        result_revision INTEGER, changed INTEGER CHECK(changed IN (0,1)), created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND result_revision IS NULL AND changed IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND result_revision IS NULL AND changed IS NULL AND resolved_at IS NOT NULL) OR
              (status='accepted' AND result_revision IS NOT NULL AND changed IS NOT NULL AND resolved_at IS NOT NULL AND result_revision=expected_revision+changed))
    )''',
    'CREATE INDEX ix_agent_playlist_entry_requests_status ON agent_playlist_entry_requests(status,created_at,id)',
)
