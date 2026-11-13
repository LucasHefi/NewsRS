"""Durable one-shot checks of local YuE2 files."""
STATEMENTS=(
    '''CREATE TABLE agent_model_verify_requests (
       id TEXT PRIMARY KEY, source TEXT NOT NULL CHECK(source IN ('local_studio','managed')),
       model TEXT NOT NULL CHECK(model IN ('yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k')),
       model_revision TEXT NOT NULL, engine_revision TEXT NOT NULL,
       status TEXT NOT NULL CHECK(status IN ('running','verified','failed','uncertain')),
       started_at REAL NOT NULL, finished_at REAL,
       CHECK((status='running' AND finished_at IS NULL) OR (status!='running' AND finished_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_model_verify_status ON agent_model_verify_requests(status,started_at,id)',
)
