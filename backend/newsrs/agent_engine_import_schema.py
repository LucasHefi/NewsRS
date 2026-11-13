"""Durable requests for a reviewed, pinned local engine import."""
STATEMENTS=(
    '''CREATE TABLE agent_engine_import_policy (
       id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_engine_import_requests (
       id TEXT PRIMARY KEY,input_json TEXT NOT NULL,dataset_tag TEXT NOT NULL,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','executing','applying','completed','uncertain','expired','rejected')),
       dispatch_hash TEXT,created INTEGER CHECK(created IS NULL OR created IN (0,1)),
       created_at REAL NOT NULL,expires_at REAL NOT NULL,started_at REAL,resolved_at REAL,
       CHECK((status IN ('pending','approved') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NULL AND created IS NULL) OR
             (status IN ('expired','rejected') AND dispatch_hash IS NULL AND started_at IS NULL AND resolved_at IS NOT NULL AND created IS NULL) OR
             (status IN ('executing','applying') AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NULL AND created IS NULL) OR
             (status='completed' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND created IS NOT NULL) OR
             (status='uncertain' AND dispatch_hash IS NOT NULL AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND created IS NULL))
    )''',
    'CREATE INDEX ix_agent_engine_import_status ON agent_engine_import_requests(status,created_at,id)',
)
