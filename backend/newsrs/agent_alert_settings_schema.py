"""Recoverable, version-fenced agent changes to alert settings."""
STATEMENTS=(
    '''CREATE TABLE agent_alert_settings_requests (
      id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('thresholds','obs_monitor')),
      expected_revision INTEGER NOT NULL CHECK(expected_revision BETWEEN 0 AND 2147483646),
      payload_json TEXT NOT NULL, result_revision INTEGER NOT NULL CHECK(result_revision BETWEEN 0 AND 2147483647),
      changed INTEGER NOT NULL CHECK(changed IN (0,1)), created_at TEXT NOT NULL,
      CHECK(result_revision=expected_revision+changed)
    )''',
)
