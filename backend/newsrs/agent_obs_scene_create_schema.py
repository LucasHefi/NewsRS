"""Durable reviewed requests to create an OBS scene."""
STATEMENTS = (
    '''CREATE TABLE agent_obs_scene_create_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_obs_scene_create_requests (
        id TEXT PRIMARY KEY, proposal_json TEXT NOT NULL, snapshot_json TEXT NOT NULL, configuration_hash TEXT NOT NULL,
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 1 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','expired','running','completed','uncertain')),
        result TEXT, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, started_at TEXT, resolved_at TEXT,
        CHECK((status='completed' AND result IS NOT NULL AND resolved_at IS NOT NULL) OR
              (status IN ('uncertain','rejected','expired') AND result IS NULL AND resolved_at IS NOT NULL) OR
              (status IN ('pending','approved','running') AND result IS NULL AND resolved_at IS NULL)),
        CHECK((status IN ('running','completed','uncertain') AND started_at IS NOT NULL) OR
              (status IN ('pending','approved','rejected','expired') AND started_at IS NULL))
    )''',
    'CREATE INDEX ix_agent_obs_scene_create_status ON agent_obs_scene_create_requests(status,created_at,id)',
)
