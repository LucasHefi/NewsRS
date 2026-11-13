"""Durable receipts for isolated agent-requested restores."""
STATEMENTS = (
    '''CREATE TABLE agent_backup_restores (
        id TEXT PRIMARY KEY, verification_id TEXT NOT NULL, backup_id TEXT NOT NULL,
        file_version TEXT NOT NULL, sha256 TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('running','completed','uncertain')),
        started_at REAL NOT NULL, finished_at REAL,
        CHECK((status='running' AND finished_at IS NULL) OR (status!='running' AND finished_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_backup_restores_status ON agent_backup_restores(status,started_at,id)',
)
