"""User policy and durable requests for agent-initiated OBS video changes."""
STATEMENTS = (
    '''CREATE TABLE agent_obs_video_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_obs_video_requests (
        id TEXT PRIMARY KEY, profile_id TEXT NOT NULL REFERENCES stream_profiles(id) ON DELETE RESTRICT,
        profile_revision INTEGER NOT NULL CHECK(profile_revision BETWEEN 1 AND 1000000),
        ticket_hash TEXT NOT NULL, target_json TEXT NOT NULL, obs_profile TEXT NOT NULL, obs_video_json TEXT NOT NULL,
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 1 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','expired','running','completed','uncertain')),
        result_json TEXT, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, started_at TEXT, resolved_at TEXT,
        CHECK((status='completed' AND result_json IS NOT NULL AND resolved_at IS NOT NULL) OR
              (status='uncertain' AND result_json IS NULL AND resolved_at IS NOT NULL) OR
              (status='rejected' AND result_json IS NULL AND resolved_at IS NOT NULL) OR
              (status='expired' AND result_json IS NULL AND resolved_at IS NOT NULL) OR
              (status IN ('pending','approved','running') AND result_json IS NULL AND resolved_at IS NULL)),
        CHECK((status IN ('running','completed','uncertain') AND started_at IS NOT NULL) OR
              (status IN ('pending','approved','rejected','expired') AND started_at IS NULL))
    )''',
    'CREATE INDEX ix_agent_obs_video_requests_status ON agent_obs_video_requests(status,created_at,id)',
)
