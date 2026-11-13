"""Durable request identities for agent-initiated backups."""
STATEMENTS = (
    '''CREATE TABLE agent_backup_creations (
        id TEXT PRIMARY KEY,
        status TEXT NOT NULL CHECK(status IN ('running','completed','uncertain')),
        started_at REAL NOT NULL, finished_at REAL,
        CHECK((status='running' AND finished_at IS NULL) OR (status!='running' AND finished_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_backup_creations_status ON agent_backup_creations(status,started_at,id)',
)
