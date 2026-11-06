"""Content-free, bounded observations of the local live audio bridge."""
STATE_EXPRESSION = """(
    (key='audio' AND state IN ('stopped','unknown','idle','starting','resetting','sending','waiting','waiting_invalid','busy','failed','skipped')) OR
    (key='effect' AND state IN ('stopped','unknown','disabled','ready','resetting','active','clipped','fallback','failed'))
)"""
STATEMENTS = (
    f"""CREATE TABLE live_alert_observation (
        key TEXT NOT NULL PRIMARY KEY CHECK (key IN ('audio','effect')),
        state TEXT NOT NULL CHECK {STATE_EXPRESSION},
        observed_at TEXT NOT NULL
    )""",
    f"""CREATE TABLE live_alert_events (
        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT CHECK (id BETWEEN 1 AND 9007199254740991),
        key TEXT NOT NULL CHECK (key IN ('audio','effect')),
        state TEXT NOT NULL CHECK {STATE_EXPRESSION},
        observed_at TEXT NOT NULL
    )""",
)
