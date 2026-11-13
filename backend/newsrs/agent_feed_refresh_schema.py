"""Policy and durable one-shot RSS refresh requests."""
STATEMENTS=(
    '''CREATE TABLE agent_feed_refresh_policy (
        id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_feed_refresh_requests (
        id TEXT PRIMARY KEY,feed_id TEXT NOT NULL,expected_version INTEGER NOT NULL CHECK(expected_version BETWEEN 0 AND 2147483647),
        expected_rule_revision INTEGER NOT NULL CHECK(expected_rule_revision BETWEEN 0 AND 2147483647),
        snapshot_json TEXT NOT NULL,policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','expired','running','completed','failed','uncertain')),
        result_json TEXT,error_code TEXT CHECK(error_code IS NULL OR error_code IN ('changed','fetch_failed')),
        created_at TEXT NOT NULL,expires_at TEXT NOT NULL,started_at TEXT,resolved_at TEXT,
        CHECK((status IN ('pending','approved') AND started_at IS NULL AND resolved_at IS NULL AND result_json IS NULL AND error_code IS NULL) OR
              (status IN ('rejected','expired') AND started_at IS NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NULL) OR
              (status='running' AND started_at IS NOT NULL AND resolved_at IS NULL AND result_json IS NULL AND error_code IS NULL) OR
              (status='completed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NOT NULL AND error_code IS NULL) OR
              (status='failed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NOT NULL) OR
              (status='uncertain' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NULL AND error_code IS NULL))
    )''',
    'CREATE INDEX ix_agent_feed_refresh_status ON agent_feed_refresh_requests(status,created_at,id)',
)
