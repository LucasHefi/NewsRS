"""Tables for browser-mediated agent session observations and revocations."""

STATEMENTS = (
    '''CREATE TABLE agent_session_policy (
       id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
       mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )''',
    '''CREATE TABLE agent_session_requests (
       id TEXT PRIMARY KEY, input_json TEXT NOT NULL, dataset_tag TEXT NOT NULL,
       policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
       status TEXT NOT NULL CHECK(status IN ('pending','approved','executing','completed','uncertain','expired','rejected')),
       output_json TEXT, created_at REAL NOT NULL, expires_at REAL NOT NULL,
       started_at REAL, resolved_at REAL,
       CHECK((status IN ('pending','approved') AND started_at IS NULL AND resolved_at IS NULL AND output_json IS NULL) OR
             (status IN ('expired','rejected') AND started_at IS NULL AND resolved_at IS NOT NULL AND output_json IS NULL) OR
             (status='executing' AND started_at IS NOT NULL AND resolved_at IS NULL AND output_json IS NULL) OR
             (status='completed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND output_json IS NOT NULL) OR
             (status='uncertain' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND output_json IS NULL))
    )''',
    'CREATE INDEX ix_agent_session_requests_status ON agent_session_requests(status,created_at,id)',
)
