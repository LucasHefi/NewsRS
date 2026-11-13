"""Durable metadata for cancelling an observed manual transfer."""
STATEMENTS=(
    '''CREATE TABLE agent_manual_transfer_cancel_policy (
       id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_manual_transfer_cancel_requests (
       id TEXT PRIMARY KEY, input_json TEXT NOT NULL, dataset_tag TEXT NOT NULL,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','executing','applying','completed','uncertain','expired','rejected')),
       dispatch_hash TEXT, result TEXT CHECK(result IS NULL OR result IN ('requested','already_requested','stale','unsupported')),
       created_at REAL NOT NULL,expires_at REAL NOT NULL,started_at REAL,resolved_at REAL,
       CHECK((status IN ('pending','approved') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NULL AND result IS NULL) OR
             (status IN ('expired','rejected') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NOT NULL AND result IS NULL) OR
             (status IN ('executing','applying') AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NULL AND result IS NULL) OR
             (status='completed' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result IS NOT NULL) OR
             (status='uncertain' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result IS NULL))
    )''',
    'CREATE INDEX ix_agent_manual_transfer_cancel_status ON agent_manual_transfer_cancel_requests(status,created_at,id)',
)
