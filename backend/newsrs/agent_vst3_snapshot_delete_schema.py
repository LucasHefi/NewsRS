"""Durable requests to remove reviewed temporary VST3 snapshots."""
STATEMENTS=(
    '''CREATE TABLE agent_vst3_snapshot_delete_policy (
       id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_vst3_snapshot_delete_requests (
       id TEXT PRIMARY KEY,input_json TEXT NOT NULL,dataset_tag TEXT NOT NULL,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','executing','applying','completed','uncertain','expired','rejected')),
       dispatch_hash TEXT,removed INTEGER CHECK(removed IS NULL OR removed=1),
       created_at REAL NOT NULL,expires_at REAL NOT NULL,started_at REAL,resolved_at REAL,
       CHECK((status IN ('pending','approved') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NULL AND removed IS NULL) OR
             (status IN ('expired','rejected') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NOT NULL AND removed IS NULL) OR
             (status IN ('executing','applying') AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NULL AND removed IS NULL) OR
             (status='completed' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND removed=1) OR
             (status='uncertain' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND removed IS NULL))
    )''',
    'CREATE INDEX ix_agent_vst3_snapshot_delete_status ON agent_vst3_snapshot_delete_requests(status,created_at,id)',
)
