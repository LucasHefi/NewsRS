"""Bounded, content-free history of locally observed alert state transitions."""
STATEMENTS = (
    """CREATE TABLE alert_observation_state (
        key TEXT NOT NULL PRIMARY KEY CHECK (key IN ('disk','feeds','jobs','gpu_temperature')),
        state TEXT NOT NULL CHECK (state IN ('normal','warning','critical','unknown')),
        coverage TEXT NOT NULL CHECK (coverage IN ('available','partial','unknown')),
        observed_at TEXT NOT NULL
    )""",
    """CREATE TABLE alert_events (
        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT CHECK (id BETWEEN 1 AND 9007199254740991),
        key TEXT NOT NULL CHECK (key IN ('disk','feeds','jobs','gpu_temperature')),
        state TEXT NOT NULL CHECK (state IN ('normal','warning','critical','unknown')),
        coverage TEXT NOT NULL CHECK (coverage IN ('available','partial','unknown')),
        observed_at TEXT NOT NULL
    )""",
)
