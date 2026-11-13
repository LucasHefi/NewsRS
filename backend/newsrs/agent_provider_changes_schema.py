"""Durable metadata only; provider keys must never be stored here."""
STATEMENTS = (
    '''CREATE TABLE agent_provider_change_policy (
       action TEXT PRIMARY KEY CHECK(action IN ('save','delete')),
       revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_provider_change_requests (
       id TEXT PRIMARY KEY, input_json TEXT NOT NULL, dataset_tag TEXT NOT NULL,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','executing','applying','completed','uncertain','expired','rejected')),
       dispatch_hash TEXT,
       result TEXT CHECK(result IS NULL OR result IN ('saved','deleted','absent','stale')),
       created_at REAL NOT NULL, expires_at REAL NOT NULL, started_at REAL, resolved_at REAL,
       CHECK((status IN ('pending','approved') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NULL AND result IS NULL) OR
             (status IN ('expired','rejected') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NOT NULL AND result IS NULL) OR
             (status IN ('executing','applying') AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NULL AND result IS NULL) OR
             (status='completed' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result IS NOT NULL) OR
             (status='uncertain' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result IS NULL))
    )''',
    'CREATE INDEX ix_agent_provider_change_requests_status ON agent_provider_change_requests(status,created_at,id)',
)
