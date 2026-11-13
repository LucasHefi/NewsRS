"""Policy and recoverable requests for music work-link cleanup."""
STATEMENTS=(
    """CREATE TABLE agent_work_link_cleanup_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )""",
    """CREATE TABLE agent_work_link_cleanup_requests (
        id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL, job_id TEXT NOT NULL, revision TEXT NOT NULL,
        size_bytes INTEGER NOT NULL CHECK(size_bytes>=44), policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','removing','completed','uncertain','rejected')),
        created_at TEXT NOT NULL, started_at TEXT, resolved_at TEXT,
        CHECK((status='pending' AND started_at IS NULL AND resolved_at IS NULL) OR
              (status='removing' AND started_at IS NOT NULL AND resolved_at IS NULL) OR
              (status='rejected' AND started_at IS NULL AND resolved_at IS NOT NULL) OR
              (status IN ('completed','uncertain') AND started_at IS NOT NULL AND resolved_at IS NOT NULL))
    )""",
    'CREATE INDEX ix_agent_work_link_cleanup_status ON agent_work_link_cleanup_requests(status,created_at,id)',
)
