"""Visual library schema shared by migrations and verified backup restore."""
STATEMENTS = (
    '''CREATE TABLE visual_assets (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        title VARCHAR(200) NOT NULL,
        media_type VARCHAR(20) NOT NULL CHECK (media_type IN ('image/png','image/jpeg','image/webp','video/mp4','video/webm')),
        size_bytes INTEGER NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 1073741824),
        sha256 VARCHAR(64) NOT NULL,
        created_at VARCHAR(32) NOT NULL
    )''',
    '''CREATE TABLE visual_scenes (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        current_revision INTEGER NOT NULL CHECK (current_revision > 0),
        created_at VARCHAR(32) NOT NULL,
        updated_at VARCHAR(32) NOT NULL
    )''',
    '''CREATE TABLE visual_scene_revisions (
        scene_id VARCHAR(36) NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence > 0),
        name VARCHAR(200) NOT NULL,
        created_at VARCHAR(32) NOT NULL,
        PRIMARY KEY (scene_id, sequence),
        FOREIGN KEY (scene_id) REFERENCES visual_scenes(id) ON DELETE RESTRICT
    )''',
    '''CREATE TABLE visual_scene_items (
        scene_id VARCHAR(36) NOT NULL,
        sequence INTEGER NOT NULL,
        position INTEGER NOT NULL CHECK (position >= 0),
        asset_id VARCHAR(36) NOT NULL,
        duration_seconds INTEGER NOT NULL CHECK (duration_seconds BETWEEN 2 AND 600),
        fit VARCHAR(8) NOT NULL CHECK (fit IN ('contain', 'cover')),
        caption VARCHAR(300) NOT NULL,
        PRIMARY KEY (scene_id, sequence, position),
        FOREIGN KEY (scene_id, sequence) REFERENCES visual_scene_revisions(scene_id, sequence) ON DELETE RESTRICT,
        FOREIGN KEY (asset_id) REFERENCES visual_assets(id) ON DELETE RESTRICT
    )''',
    '''CREATE TRIGGER visual_scene_revisions_no_update BEFORE UPDATE ON visual_scene_revisions
        BEGIN SELECT RAISE(ABORT, 'visual scene history is immutable'); END''',
    '''CREATE TRIGGER visual_scene_revisions_no_delete BEFORE DELETE ON visual_scene_revisions
        BEGIN SELECT RAISE(ABORT, 'visual scene history is immutable'); END''',
    '''CREATE TRIGGER visual_scene_items_no_update BEFORE UPDATE ON visual_scene_items
        BEGIN SELECT RAISE(ABORT, 'visual scene history is immutable'); END''',
    '''CREATE TRIGGER visual_scene_items_no_delete BEFORE DELETE ON visual_scene_items
        BEGIN SELECT RAISE(ABORT, 'visual scene history is immutable'); END''',
)
