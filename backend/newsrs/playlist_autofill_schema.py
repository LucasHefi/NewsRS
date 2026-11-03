"""Shared upgrade statements for the opt-in approval-to-playlist rule."""
STATEMENTS = (
    "ALTER TABLE playlist_rules ADD COLUMN auto_add_approved BOOLEAN NOT NULL DEFAULT 0 CHECK (auto_add_approved IN (0, 1))",
    "ALTER TABLE playlist_events ADD COLUMN origin VARCHAR(16) NOT NULL DEFAULT 'manual' CHECK (origin IN ('manual', 'approval') AND (origin != 'approval' OR action = 'added'))",
)
