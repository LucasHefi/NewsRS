"""Settings and bounded history for explicit, read-only OBS observation."""

STATEMENTS = (
    '''CREATE TABLE obs_alert_monitor (
        id INTEGER NOT NULL PRIMARY KEY CHECK (id=1),
        enabled INTEGER NOT NULL CHECK (typeof(enabled)='integer' AND enabled IN (0,1)),
        revision INTEGER NOT NULL CHECK (typeof(revision)='integer' AND revision BETWEEN 1 AND 2147483647),
        state TEXT NOT NULL CHECK (state IN ('disabled','starting','active','inactive','inactive_after_active','reconnecting','unavailable')),
        last_attempt_at TEXT,
        last_success_at TEXT,
        CHECK ((enabled=0 AND state='disabled') OR (enabled=1 AND state!='disabled'))
    )''',
    '''CREATE TABLE obs_alert_events (
        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT CHECK (id BETWEEN 1 AND 9007199254740991),
        state TEXT NOT NULL CHECK (state IN ('disabled','starting','active','inactive','inactive_after_active','reconnecting','unavailable')),
        observed_at TEXT NOT NULL
    )''',
)
