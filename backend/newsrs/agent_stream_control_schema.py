"""Durable agent stream-control requests and user confirmation policy."""
STATEMENTS = (
    '''CREATE TABLE agent_stream_control_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_stream_control_requests (
        id TEXT PRIMARY KEY, action TEXT NOT NULL CHECK(action IN ('start','stop')), ticket_hash TEXT NOT NULL,
        snapshot_json TEXT NOT NULL, policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 1 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','expired','running','completed','uncertain')),
        result_json TEXT, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, started_at TEXT, resolved_at TEXT,
        CHECK((status='completed' AND result_json IS NOT NULL AND resolved_at IS NOT NULL) OR
              (status IN ('uncertain','rejected','expired') AND result_json IS NULL AND resolved_at IS NOT NULL) OR
              (status IN ('pending','approved','running') AND result_json IS NULL AND resolved_at IS NULL)),
        CHECK((status IN ('running','completed','uncertain') AND started_at IS NOT NULL) OR
              (status IN ('pending','approved','rejected','expired') AND started_at IS NULL))
    )''',
    'CREATE INDEX ix_agent_stream_control_requests_status ON agent_stream_control_requests(status,created_at,id)',
)
