"""User review policy and durable agent article-decision requests."""
STATEMENTS = (
    '''CREATE TABLE agent_article_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_article_requests (
        id TEXT PRIMARY KEY, article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE RESTRICT,
        expected_revision_id TEXT NOT NULL REFERENCES article_revisions(id) ON DELETE RESTRICT,
        expected_sequence INTEGER NOT NULL CHECK(expected_sequence BETWEEN 0 AND 2147483646),
        decision TEXT NOT NULL CHECK(decision IN ('selected','rejected','deferred')),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 1 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        result_sequence INTEGER, changed INTEGER CHECK(changed IN (0,1)), created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND result_sequence IS NULL AND changed IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND result_sequence IS NULL AND changed IS NULL AND resolved_at IS NOT NULL) OR
              (status='accepted' AND result_sequence IS NOT NULL AND changed IS NOT NULL AND resolved_at IS NOT NULL AND result_sequence=expected_sequence+changed))
    )''',
    'CREATE INDEX ix_agent_article_requests_status ON agent_article_requests(status,created_at,id)',
)
