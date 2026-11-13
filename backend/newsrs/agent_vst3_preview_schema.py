"""Reviewable temporary VST3 previews, metadata and cleanup state."""
STATEMENTS=(
    """CREATE TABLE agent_vst3_preview_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )""",
    """CREATE TABLE agent_vst3_preview_requests (
        id TEXT PRIMARY KEY, request_json TEXT NOT NULL, source_json TEXT NOT NULL, policy_revision INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','approved','running','ready','failed','uncertain','expired','rejected')),
        result_json TEXT, error_code TEXT, cleanup_status TEXT NOT NULL CHECK(cleanup_status IN ('none','pending','removed','retained')),
        reserved_bytes INTEGER NOT NULL CHECK(reserved_bytes BETWEEN 1 AND 116248576),
        created_at REAL NOT NULL, expires_at REAL NOT NULL, started_at REAL, resolved_at REAL,
        CHECK((status IN ('pending','approved') AND started_at IS NULL AND resolved_at IS NULL AND result_json IS NULL AND error_code IS NULL AND cleanup_status='none') OR
              (status='rejected' AND started_at IS NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NULL AND cleanup_status='none') OR
              (status='running' AND started_at IS NOT NULL AND resolved_at IS NULL AND result_json IS NULL AND error_code IS NULL AND cleanup_status='none') OR
              (status='ready' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NOT NULL AND error_code IS NULL AND cleanup_status='none') OR
              (status='failed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NOT NULL AND cleanup_status='none') OR
              (status='uncertain' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NULL AND cleanup_status='none') OR
              (status='expired' AND resolved_at IS NOT NULL AND error_code IS NULL AND ((result_json IS NULL AND cleanup_status='none') OR (started_at IS NOT NULL AND result_json IS NOT NULL AND cleanup_status IN ('pending','removed','retained')))))
    )""",
    'CREATE INDEX ix_agent_vst3_preview_status ON agent_vst3_preview_requests(status,created_at,id)',
)
