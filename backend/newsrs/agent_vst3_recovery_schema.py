"""Separate policies and durable agent requests for interrupted VST3 saves."""
STATEMENTS=(
    """CREATE TABLE agent_vst3_recovery_policy (
        action TEXT PRIMARY KEY CHECK(action IN ('recover','discard')),
        revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )""",
    """CREATE TABLE agent_vst3_recovery_requests (
        id TEXT PRIMARY KEY, action TEXT NOT NULL CHECK(action IN ('recover','discard')),
        target_id TEXT NOT NULL, context_json TEXT NOT NULL, context_sha256 TEXT NOT NULL,
        policy_revision INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','approved','running','completed','uncertain','expired','rejected')),
        result_json TEXT, created_at REAL NOT NULL, expires_at REAL NOT NULL, started_at REAL, resolved_at REAL,
        CHECK((status IN ('pending','approved') AND started_at IS NULL AND resolved_at IS NULL AND result_json IS NULL) OR
              (status IN ('expired','rejected') AND started_at IS NULL AND resolved_at IS NOT NULL AND result_json IS NULL) OR
              (status='running' AND started_at IS NOT NULL AND resolved_at IS NULL AND result_json IS NULL) OR
              (status='completed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NOT NULL) OR
              (status='uncertain' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NULL))
    )""",
    'CREATE INDEX ix_agent_vst3_recovery_status ON agent_vst3_recovery_requests(status,created_at,id)',
)
