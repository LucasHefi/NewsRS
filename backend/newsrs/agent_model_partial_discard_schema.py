"""Durable requests to discard a reviewed set of partial model files."""
STATEMENTS=(
    '''CREATE TABLE agent_model_partial_discard_policy (
       id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_model_partial_discard_requests (
       id TEXT PRIMARY KEY,input_json TEXT NOT NULL,dataset_tag TEXT NOT NULL,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','executing','applying','completed','uncertain','expired','rejected')),
       dispatch_hash TEXT,removed_bytes INTEGER CHECK(removed_bytes IS NULL OR removed_bytes BETWEEN 0 AND 9007199254740991),
       created_at REAL NOT NULL,expires_at REAL NOT NULL,started_at REAL,resolved_at REAL,
       CHECK((status IN ('pending','approved') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NULL AND removed_bytes IS NULL) OR
             (status IN ('expired','rejected') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NOT NULL AND removed_bytes IS NULL) OR
             (status IN ('executing','applying') AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NULL AND removed_bytes IS NULL) OR
             (status='completed' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND removed_bytes IS NOT NULL) OR
             (status='uncertain' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND removed_bytes IS NULL))
    )''',
    'CREATE INDEX ix_agent_model_partial_discard_status ON agent_model_partial_discard_requests(status,created_at,id)',
)
