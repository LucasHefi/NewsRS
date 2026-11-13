"""Independent consent and durable receipts for deleting RSS sources."""
STATEMENTS = (
    """CREATE TABLE agent_feed_delete_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )""",
    """CREATE TABLE agent_feed_delete_requests (
        id TEXT PRIMARY KEY, feed_id TEXT NOT NULL,
        expected_version INTEGER NOT NULL CHECK(expected_version BETWEEN 0 AND 2147483647),
        expected_rule_revision INTEGER NOT NULL CHECK(expected_rule_revision BETWEEN 0 AND 2147483647),
        snapshot_json TEXT NOT NULL CHECK(length(snapshot_json)<=8192),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND resolved_at IS NULL) OR (status IN ('accepted','rejected') AND resolved_at IS NOT NULL))
    )""",
    'CREATE INDEX ix_agent_feed_delete_requests_status ON agent_feed_delete_requests(status,created_at,id)',
)
