"""Durable requests for choosing a verified YuE2 model source."""
STATEMENTS=(
    """CREATE TABLE agent_model_selection_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )""",
    """CREATE TABLE agent_model_selection_requests (
        id TEXT PRIMARY KEY, source TEXT NOT NULL CHECK(source IN ('local_studio','managed')),
        model TEXT NOT NULL CHECK(model IN ('yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k')),
        expected_revision INTEGER NOT NULL CHECK(expected_revision BETWEEN 0 AND 2147483646),
        previous_source TEXT NOT NULL CHECK(previous_source IN ('local_studio','managed')),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        result_revision INTEGER, created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND result_revision IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND result_revision IS NULL AND resolved_at IS NOT NULL) OR
              (status='accepted' AND result_revision IN (expected_revision,expected_revision+1) AND resolved_at IS NOT NULL))
    )""",
    'CREATE INDEX ix_agent_model_selection_status ON agent_model_selection_requests(status,created_at,id)',
)
