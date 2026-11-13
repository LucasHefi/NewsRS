"""Durable requests for explicit user acknowledgement of pinned model terms."""
STATEMENTS = (
    '''CREATE TABLE agent_model_license_requests (
        id TEXT PRIMARY KEY, model_family TEXT NOT NULL CHECK(model_family IN ('yue2','acestep')),
        repository TEXT NOT NULL, revision TEXT NOT NULL, license_id TEXT NOT NULL, license_url TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','completed','rejected')),
        acknowledgment_id TEXT REFERENCES model_license_acknowledgments(id) ON DELETE RESTRICT,
        created_at REAL NOT NULL, resolved_at REAL,
        CHECK((status='pending' AND acknowledgment_id IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND acknowledgment_id IS NULL AND resolved_at IS NOT NULL) OR
              (status='completed' AND acknowledgment_id IS NOT NULL AND resolved_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_model_license_status ON agent_model_license_requests(status,created_at,id)',
)
