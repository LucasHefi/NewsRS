"""Durable idempotency receipts for agent changes to stored VST3 presets."""
STATEMENTS = (
    """CREATE TABLE agent_vst3_setting_requests (
        id TEXT PRIMARY KEY,
        operation TEXT NOT NULL CHECK(operation IN ('create','delete')),
        input_json TEXT NOT NULL CHECK(length(input_json)<=16384),
        snapshot_json TEXT NOT NULL CHECK(length(snapshot_json)<=16384),
        created_at TEXT NOT NULL
    )""",
    'CREATE INDEX ix_agent_vst3_setting_requests_created ON agent_vst3_setting_requests(created_at,id)',
)
