"""Ephemeral idle-player presence and durable one-shot start requests."""
STATEMENTS=(
    '''CREATE TABLE idle_player_epoch (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 0 AND 2147483647))''',
    'INSERT INTO idle_player_epoch(id,revision) VALUES(1,0)',
    '''CREATE TABLE idle_player_presence (
        id INTEGER PRIMARY KEY CHECK(id=1), player_id TEXT NOT NULL, secret_hash TEXT NOT NULL,
        transition INTEGER NOT NULL CHECK(transition BETWEEN 0 AND 2147483647), reported_at REAL NOT NULL
    )''',
    '''CREATE TABLE agent_local_start_requests (
        id TEXT PRIMARY KEY, player_id TEXT NOT NULL, entry_id TEXT NOT NULL,
        transition INTEGER NOT NULL CHECK(transition BETWEEN 0 AND 2147483647),
        playlist_revision INTEGER NOT NULL CHECK(playlist_revision BETWEEN 0 AND 2147483647),
        rules_revision INTEGER NOT NULL CHECK(rules_revision BETWEEN 0 AND 2147483647),
        lease_epoch INTEGER NOT NULL CHECK(lease_epoch BETWEEN 0 AND 2147483647),
        title TEXT NOT NULL, source_title TEXT NOT NULL,
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','ready','delivered','completed','failed','rejected','expired','uncertain')),
        created_at REAL NOT NULL, expires_at REAL NOT NULL, delivered_at REAL, resolved_at REAL,
        claim_hash TEXT, result_code TEXT CHECK(result_code IS NULL OR result_code IN ('applied','changed','unavailable')),
        CHECK((status IN ('pending','ready') AND delivered_at IS NULL AND resolved_at IS NULL AND claim_hash IS NULL AND result_code IS NULL) OR
              (status IN ('rejected','expired') AND delivered_at IS NULL AND resolved_at IS NOT NULL AND claim_hash IS NULL AND result_code IS NULL) OR
              (status='delivered' AND delivered_at IS NOT NULL AND resolved_at IS NULL AND claim_hash IS NOT NULL AND result_code IS NULL) OR
              (status='completed' AND delivered_at IS NOT NULL AND resolved_at IS NOT NULL AND claim_hash IS NULL AND result_code='applied') OR
              (status='failed' AND delivered_at IS NOT NULL AND resolved_at IS NOT NULL AND claim_hash IS NULL AND result_code IN ('changed','unavailable')) OR
              (status='uncertain' AND delivered_at IS NOT NULL AND resolved_at IS NOT NULL AND claim_hash IS NULL AND result_code IS NULL))
    )''',
    'CREATE INDEX ix_agent_local_start_status ON agent_local_start_requests(status,created_at,id)',
)
