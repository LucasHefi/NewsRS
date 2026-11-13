"""Durable user review policy for changes to saved visual scenes."""
STATEMENTS = (
    '''CREATE TABLE agent_scene_library_policy (
       id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct')))''',
    '''CREATE TABLE agent_scene_library_requests (
       id TEXT PRIMARY KEY, scene_id TEXT NOT NULL, expected_revision INTEGER NOT NULL CHECK(expected_revision BETWEEN 0 AND 1000000),
       proposal_json TEXT NOT NULL CHECK(length(proposal_json)<=131072),
       before_json TEXT CHECK(before_json IS NULL OR length(before_json)<=131072),
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
       result_revision INTEGER, created_at TEXT NOT NULL, resolved_at TEXT,
       CHECK((status='pending' AND result_revision IS NULL AND resolved_at IS NULL) OR
             (status='rejected' AND result_revision IS NULL AND resolved_at IS NOT NULL) OR
             (status='accepted' AND result_revision=expected_revision+1 AND resolved_at IS NOT NULL)),
       CHECK((expected_revision=0 AND before_json IS NULL) OR (expected_revision>0 AND before_json IS NOT NULL)))''',
    'CREATE INDEX ix_agent_scene_library_requests_status ON agent_scene_library_requests(status,created_at,id)',
)
