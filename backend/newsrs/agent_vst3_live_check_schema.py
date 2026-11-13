"""Reviewable one-shot tests of an immutable live VST3 snapshot."""
STATEMENTS=(
    '''CREATE TABLE agent_vst3_live_check_policy (
       id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_vst3_live_check_requests (
       id TEXT PRIMARY KEY,input_json TEXT NOT NULL,dataset_tag TEXT NOT NULL,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','running','completed','uncertain','expired','rejected')),
       result_json TEXT,created_at REAL NOT NULL,expires_at REAL NOT NULL,started_at REAL,resolved_at REAL,
       CHECK((status IN ('pending','approved') AND started_at IS NULL AND resolved_at IS NULL AND result_json IS NULL) OR
             (status IN ('expired','rejected') AND started_at IS NULL AND resolved_at IS NOT NULL AND result_json IS NULL) OR
             (status='running' AND started_at IS NOT NULL AND resolved_at IS NULL AND result_json IS NULL) OR
             (status='completed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NOT NULL) OR
             (status='uncertain' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND result_json IS NULL))
    )''',
    'CREATE INDEX ix_agent_vst3_live_check_status ON agent_vst3_live_check_requests(status,created_at,id)',
)
