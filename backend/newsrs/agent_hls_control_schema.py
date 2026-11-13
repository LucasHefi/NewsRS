"""Durable, independently reviewed local HLS bridge actions."""
STATEMENTS=(
    '''CREATE TABLE agent_hls_control_policy (
       action TEXT PRIMARY KEY CHECK(action IN ('start','stop','skip','effect-bypass')),
       revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_hls_control_requests (
       id TEXT PRIMARY KEY, action TEXT NOT NULL CHECK(action IN ('start','stop','skip','effect-bypass')),
       input_json TEXT NOT NULL, dataset_tag TEXT NOT NULL,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','running','executing','completed','uncertain','expired','rejected')),
       result TEXT CHECK(result IS NULL OR result IN ('applied','changed','unavailable')),
       created_at REAL NOT NULL, expires_at REAL NOT NULL, started_at REAL, resolved_at REAL,
       CHECK((status IN ('pending','approved') AND started_at IS NULL AND resolved_at IS NULL AND result IS NULL) OR
             (status IN ('expired','rejected') AND started_at IS NULL AND resolved_at IS NOT NULL AND result IS NULL) OR
             (status IN ('running','executing') AND started_at IS NOT NULL AND resolved_at IS NULL AND result IS NULL) OR
             (status='completed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result IS NOT NULL) OR
             (status='uncertain' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result IS NULL))
    )''',
    'CREATE INDEX ix_agent_hls_control_status ON agent_hls_control_requests(status,created_at,id)',
)
