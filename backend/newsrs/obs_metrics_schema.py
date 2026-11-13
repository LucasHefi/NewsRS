"""Shared migration and isolated-restore schema for OBS observations."""

STATEMENTS = (
    '''CREATE TABLE obs_metric_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        observed_at TEXT NOT NULL,
        segment TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('active','inactive','reconnecting','unavailable')),
        bitrate_kbps REAL CHECK(bitrate_kbps IS NULL OR bitrate_kbps >= 0),
        fps REAL CHECK(fps IS NULL OR fps BETWEEN 0 AND 1000),
        skipped_delta INTEGER CHECK(skipped_delta IS NULL OR skipped_delta >= 0),
        frames_delta INTEGER CHECK(frames_delta IS NULL OR frames_delta >= 0),
        cpu_percent REAL CHECK(cpu_percent IS NULL OR cpu_percent BETWEEN 0 AND 100),
        memory_percent REAL CHECK(memory_percent IS NULL OR memory_percent BETWEEN 0 AND 100),
        CHECK((skipped_delta IS NULL) = (frames_delta IS NULL)),
        CHECK(skipped_delta IS NULL OR skipped_delta <= frames_delta)
    )''',
    'CREATE INDEX ix_obs_metric_samples_time ON obs_metric_samples(observed_at, id)',
)
