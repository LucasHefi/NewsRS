"""Shared migration/restore schema for immutable music style revisions."""

STATEMENTS = (
    '''CREATE TABLE music_styles (
        id VARCHAR(36) PRIMARY KEY NOT NULL,
        created_at VARCHAR(32) NOT NULL
    )''',
    '''CREATE TABLE music_style_revisions (
        id VARCHAR(36) PRIMARY KEY NOT NULL,
        style_id VARCHAR(36) NOT NULL REFERENCES music_styles(id) ON DELETE RESTRICT,
        sequence INTEGER NOT NULL CHECK (sequence > 0),
        name VARCHAR(160) NOT NULL CHECK (length(name) BETWEEN 1 AND 160),
        description VARCHAR(1000) NOT NULL CHECK (length(description) <= 1000),
        instruction VARCHAR(500) NOT NULL CHECK (length(instruction) BETWEEN 1 AND 500),
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
        created_at VARCHAR(32) NOT NULL,
        UNIQUE (style_id, sequence)
    )''',
    '''CREATE TRIGGER music_style_revisions_no_update BEFORE UPDATE ON music_style_revisions
        BEGIN SELECT RAISE(ABORT, 'music style revisions are immutable'); END''',
    '''CREATE TRIGGER music_style_revisions_no_delete BEFORE DELETE ON music_style_revisions
        BEGIN SELECT RAISE(ABORT, 'music style revisions are immutable'); END''',
    '''ALTER TABLE generation_jobs ADD COLUMN style_revision_id VARCHAR(36)
        REFERENCES music_style_revisions(id) ON DELETE RESTRICT''',
)
