"""Durable, one-shot requests to a cooperating local browser player."""
STATEMENTS=(
    """CREATE TABLE agent_local_control_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )""",
    """CREATE TABLE agent_local_control_requests (
        id TEXT PRIMARY KEY, action TEXT NOT NULL CHECK(action IN ('pause','resume','stop','next','previous','seek')),
        player_id TEXT NOT NULL, entry_id TEXT NOT NULL, phase TEXT NOT NULL CHECK(phase IN ('playing','paused')),
        transition INTEGER NOT NULL CHECK(transition BETWEEN 0 AND 2147483647),
        playlist_revision INTEGER NOT NULL CHECK(playlist_revision BETWEEN 0 AND 2147483647),
        rules_revision INTEGER NOT NULL CHECK(rules_revision BETWEEN 0 AND 2147483647),
        seek_seconds REAL, title TEXT NOT NULL, source_title TEXT NOT NULL,
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','ready','delivered','completed','failed','rejected','expired','uncertain')),
        created_at REAL NOT NULL, expires_at REAL NOT NULL, delivered_at REAL, resolved_at REAL,
        claim_hash TEXT, result_code TEXT CHECK(result_code IS NULL OR result_code IN ('applied','changed','unavailable')),
        CHECK((action='seek' AND seek_seconds IS NOT NULL AND seek_seconds>=0 AND seek_seconds<=604800) OR (action!='seek' AND seek_seconds IS NULL)),
        CHECK((status IN ('pending','ready') AND delivered_at IS NULL AND resolved_at IS NULL AND claim_hash IS NULL AND result_code IS NULL) OR
              (status IN ('rejected','expired') AND delivered_at IS NULL AND resolved_at IS NOT NULL AND claim_hash IS NULL AND result_code IS NULL) OR
              (status='delivered' AND delivered_at IS NOT NULL AND resolved_at IS NULL AND claim_hash IS NOT NULL AND result_code IS NULL) OR
              (status='completed' AND delivered_at IS NOT NULL AND resolved_at IS NOT NULL AND claim_hash IS NULL AND result_code='applied') OR
              (status='failed' AND delivered_at IS NOT NULL AND resolved_at IS NOT NULL AND claim_hash IS NULL AND result_code IN ('changed','unavailable')) OR
              (status='uncertain' AND delivered_at IS NOT NULL AND resolved_at IS NOT NULL AND claim_hash IS NULL AND result_code IS NULL))
    )""",
    'CREATE INDEX ix_agent_local_control_status ON agent_local_control_requests(status,created_at,id)',
)
