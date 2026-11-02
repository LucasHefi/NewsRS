"""Scene revision transition; shared by migration and archive restoration."""
STATEMENTS = (
    "ALTER TABLE visual_scene_revisions ADD COLUMN transition VARCHAR(8) "
    "NOT NULL DEFAULT 'cut' CHECK (transition IN ('cut', 'fade'))",
)
