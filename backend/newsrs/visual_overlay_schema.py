"""Immutable image overlays attached to individual scene revisions."""
STATEMENTS = (
    '''CREATE TABLE visual_scene_overlays (
        scene_id VARCHAR(36) NOT NULL,
        sequence INTEGER NOT NULL,
        position INTEGER NOT NULL CHECK (position BETWEEN 0 AND 9),
        asset_id VARCHAR(36) NOT NULL,
        x_percent INTEGER NOT NULL CHECK (x_percent BETWEEN 0 AND 100),
        y_percent INTEGER NOT NULL CHECK (y_percent BETWEEN 0 AND 100),
        width_percent INTEGER NOT NULL CHECK (width_percent BETWEEN 1 AND 100),
        opacity_percent INTEGER NOT NULL CHECK (opacity_percent BETWEEN 1 AND 100),
        PRIMARY KEY (scene_id, sequence, position),
        FOREIGN KEY (scene_id, sequence) REFERENCES visual_scene_revisions(scene_id, sequence) ON DELETE RESTRICT,
        FOREIGN KEY (asset_id) REFERENCES visual_assets(id) ON DELETE RESTRICT
    )''',
    '''CREATE TRIGGER visual_scene_overlays_no_update BEFORE UPDATE ON visual_scene_overlays
        BEGIN SELECT RAISE(ABORT, 'visual scene history is immutable'); END''',
    '''CREATE TRIGGER visual_scene_overlays_no_delete BEFORE DELETE ON visual_scene_overlays
        BEGIN SELECT RAISE(ABORT, 'visual scene history is immutable'); END''',
)
