"""Separate user consent and durable requests for agent source-selection rules."""
STATEMENTS = (
    '''CREATE TABLE agent_feed_rule_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_feed_rule_requests (
        id TEXT PRIMARY KEY, feed_id TEXT NOT NULL,
        expected_version INTEGER NOT NULL CHECK(expected_version BETWEEN 0 AND 2147483647),
        expected_rule_revision INTEGER NOT NULL CHECK(expected_rule_revision BETWEEN 0 AND 2147483646),
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), terms_json TEXT NOT NULL CHECK(length(terms_json)<=8192),
        max_age_hours INTEGER CHECK(max_age_hours IS NULL OR max_age_hours BETWEEN 1 AND 720),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')), result_revision INTEGER,
        created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND result_revision IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND result_revision IS NULL AND resolved_at IS NOT NULL) OR
              (status='accepted' AND result_revision IN (expected_rule_revision,expected_rule_revision+1) AND resolved_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_feed_rule_requests_status ON agent_feed_rule_requests(status,created_at,id)',
)
