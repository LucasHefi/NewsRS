"""Separately controlled, durable proposals for RSS conflict decisions."""
STATEMENTS=(
    """CREATE TABLE agent_feed_conflict_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )""",
    """CREATE TABLE agent_feed_conflict_requests (
        id TEXT PRIMARY KEY, feed_id TEXT NOT NULL, conflict_id TEXT NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('skip','reopen','assign','create')),
        expected_token TEXT NOT NULL CHECK(length(expected_token)=64), article_id TEXT, expected_revision_id TEXT,
        context_json TEXT NOT NULL CHECK(length(context_json)<=262144),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        result_json TEXT CHECK(result_json IS NULL OR length(result_json)<=2048),
        created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((action='assign' AND article_id IS NOT NULL AND expected_revision_id IS NOT NULL) OR
              (action!='assign' AND article_id IS NULL AND expected_revision_id IS NULL)),
        CHECK((status='pending' AND resolved_at IS NULL AND result_json IS NULL) OR
              (status='rejected' AND resolved_at IS NOT NULL AND result_json IS NULL) OR
              (status='accepted' AND resolved_at IS NOT NULL AND result_json IS NOT NULL))
    )""",
    'CREATE INDEX ix_agent_feed_conflict_requests_status ON agent_feed_conflict_requests(status,created_at,id)',
)
