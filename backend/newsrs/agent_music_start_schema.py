"""Durable one-shot proposals to launch one versioned music job."""
STATEMENTS=(
    '''CREATE TABLE agent_music_start_policy (
       id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_music_start_requests (
       id TEXT PRIMARY KEY, job_id TEXT NOT NULL, expected_sequence INTEGER NOT NULL CHECK(expected_sequence BETWEEN 1 AND 2147483646),
       model TEXT NOT NULL, preference_revision INTEGER, ace_root_tag TEXT,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','dispatching','launched','failed','uncertain','expired','rejected')),
       created_at REAL NOT NULL, expires_at REAL NOT NULL, started_at REAL, resolved_at REAL, deadline REAL,
       CHECK((preference_revision IS NOT NULL AND ace_root_tag IS NULL) OR (preference_revision IS NULL AND ace_root_tag IS NOT NULL)),
       CHECK((status IN ('pending','approved') AND started_at IS NULL AND resolved_at IS NULL AND deadline IS NULL) OR
             (status IN ('expired','rejected') AND started_at IS NULL AND resolved_at IS NOT NULL AND deadline IS NULL) OR
             (status='dispatching' AND started_at IS NOT NULL AND resolved_at IS NULL AND deadline IS NOT NULL) OR
             (status IN ('launched','failed','uncertain') AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND deadline IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_music_start_status ON agent_music_start_requests(status,created_at,id)',
)
