"""Durable verification receipts for agent-supplied archive identities."""
STATEMENTS = (
    '''CREATE TABLE agent_backup_verifications (
        id TEXT PRIMARY KEY, backup_id TEXT NOT NULL, file_version TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('running','verified','failed','uncertain')),
        sha256 TEXT, started_at REAL NOT NULL, finished_at REAL,
        CHECK((status='running' AND finished_at IS NULL AND sha256 IS NULL) OR
              (status='verified' AND finished_at IS NOT NULL AND sha256 IS NOT NULL) OR
              (status IN ('failed','uncertain') AND finished_at IS NOT NULL AND sha256 IS NULL))
    )''',
    'CREATE INDEX ix_agent_backup_verifications_status ON agent_backup_verifications(status,started_at,id)',
)
