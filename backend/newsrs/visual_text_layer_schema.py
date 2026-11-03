"""Immutable text layers attached to individual scene revisions."""

STATEMENTS = (
    '''CREATE TABLE visual_scene_text_layers (
        scene_id VARCHAR(36) NOT NULL,
        sequence INTEGER NOT NULL,
        position INTEGER NOT NULL CHECK (position BETWEEN 0 AND 9),
        content VARCHAR(300) NOT NULL CHECK (length(content) BETWEEN 1 AND 300),
        x_percent INTEGER NOT NULL CHECK (x_percent BETWEEN 0 AND 100),
        y_percent INTEGER NOT NULL CHECK (y_percent BETWEEN 0 AND 100),
        width_percent INTEGER NOT NULL CHECK (width_percent BETWEEN 1 AND 100),
        size_percent INTEGER NOT NULL CHECK (size_percent BETWEEN 1 AND 12),
        opacity_percent INTEGER NOT NULL CHECK (opacity_percent BETWEEN 1 AND 100),
        color VARCHAR(7) NOT NULL CHECK (color GLOB '#[0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F]'),
        background VARCHAR(8) NOT NULL CHECK (background IN ('none', 'dark')),
        alignment VARCHAR(8) NOT NULL CHECK (alignment IN ('left', 'center', 'right')),
        PRIMARY KEY (scene_id, sequence, position),
        FOREIGN KEY (scene_id, sequence) REFERENCES visual_scene_revisions(scene_id, sequence) ON DELETE RESTRICT
    )''',
    '''CREATE TRIGGER visual_scene_text_layers_no_update BEFORE UPDATE ON visual_scene_text_layers
        BEGIN SELECT RAISE(ABORT, 'visual scene history is immutable'); END''',
    '''CREATE TRIGGER visual_scene_text_layers_no_delete BEFORE DELETE ON visual_scene_text_layers
        BEGIN SELECT RAISE(ABORT, 'visual scene history is immutable'); END''',
)
