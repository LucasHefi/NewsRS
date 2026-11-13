"""Reviewable and recoverable agent requests for offline VST3 copies."""
STATEMENTS=(
    """CREATE TABLE agent_vst3_render_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )""",
    """CREATE TABLE agent_vst3_render_requests (
        id TEXT PRIMARY KEY, request_json TEXT NOT NULL, source_json TEXT NOT NULL, policy_revision INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','approved','running','completed','failed','uncertain','expired','rejected')),
        result_json TEXT, error_code TEXT, created_at REAL NOT NULL, expires_at REAL NOT NULL, started_at REAL, resolved_at REAL,
        CHECK((status IN ('pending','approved') AND started_at IS NULL AND resolved_at IS NULL AND result_json IS NULL AND error_code IS NULL) OR
              (status IN ('expired','rejected') AND started_at IS NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NULL) OR
              (status='running' AND started_at IS NOT NULL AND resolved_at IS NULL AND result_json IS NULL AND error_code IS NULL) OR
              (status='completed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NOT NULL AND error_code IS NULL) OR
              (status='failed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NOT NULL) OR
              (status='uncertain' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NULL))
    )""",
    'CREATE INDEX ix_agent_vst3_render_status ON agent_vst3_render_requests(status,created_at,id)',
)
