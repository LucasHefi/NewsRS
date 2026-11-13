"""Durable playlist rule requests and independently versioned confirmation policy."""
STATEMENTS = (
    '''CREATE TABLE agent_playlist_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_playlist_rule_requests (
        id TEXT PRIMARY KEY, expected_revision INTEGER NOT NULL CHECK(expected_revision BETWEEN 0 AND 2147483646),
        repeat INTEGER NOT NULL CHECK(repeat IN (0,1)), skip_invalid INTEGER NOT NULL CHECK(skip_invalid IN (0,1)),
        auto_add_approved INTEGER NOT NULL CHECK(auto_add_approved IN (0,1)), policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')), result_revision INTEGER,
        created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND result_revision IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND result_revision IS NULL AND resolved_at IS NOT NULL) OR
              (status='accepted' AND result_revision IS NOT NULL AND result_revision=expected_revision+1 AND resolved_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_playlist_rule_requests_status ON agent_playlist_rule_requests(status, created_at, id)',
)
