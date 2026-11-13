"""Separately controlled, durable OPML import requests."""
STATEMENTS = (
    """CREATE TABLE agent_opml_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )""",
    """CREATE TABLE agent_opml_requests (
        id TEXT PRIMARY KEY, content_sha256 TEXT NOT NULL CHECK(length(content_sha256)=64),
        snapshot_json TEXT NOT NULL CHECK(length(snapshot_json)<=2097152),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        result_json TEXT CHECK(result_json IS NULL OR length(result_json)<=65536),
        created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND resolved_at IS NULL AND result_json IS NULL) OR
              (status='rejected' AND resolved_at IS NOT NULL AND result_json IS NULL) OR
              (status='accepted' AND resolved_at IS NOT NULL AND result_json IS NOT NULL))
    )""",
    'CREATE INDEX ix_agent_opml_requests_status ON agent_opml_requests(status,created_at,id)',
)
