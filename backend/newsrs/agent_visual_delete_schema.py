"""Policy and durable outcomes for agent-proposed visual asset deletion."""
STATEMENTS = (
    """CREATE TABLE agent_visual_delete_policy (
        id INTEGER PRIMARY KEY CHECK(id=1),
        revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('review','direct'))
    )""",
    """CREATE TABLE agent_visual_delete_requests (
        id TEXT PRIMARY KEY, asset_id TEXT NOT NULL, snapshot_json TEXT NOT NULL,
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','removing','completed','uncertain','rejected')),
        file_removed INTEGER CHECK(file_removed IS NULL OR file_removed IN (0,1)),
        directory_synced INTEGER CHECK(directory_synced IS NULL OR directory_synced IN (0,1)),
        created_at TEXT NOT NULL, started_at TEXT, resolved_at TEXT,
        CHECK((status='pending' AND started_at IS NULL AND resolved_at IS NULL AND file_removed IS NULL AND directory_synced IS NULL) OR
              (status='removing' AND started_at IS NOT NULL AND resolved_at IS NULL AND file_removed IS NULL AND directory_synced IS NULL) OR
              (status='rejected' AND started_at IS NULL AND resolved_at IS NOT NULL AND file_removed IS NULL AND directory_synced IS NULL) OR
              (status='uncertain' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND file_removed IS NULL AND directory_synced IS NULL) OR
              (status='completed' AND started_at IS NOT NULL AND resolved_at IS NOT NULL AND file_removed IS NOT NULL AND directory_synced IS NOT NULL AND (file_removed=1 OR directory_synced=0)))
    )""",
    'CREATE INDEX ix_agent_visual_delete_status ON agent_visual_delete_requests(status,created_at,id)',
)
