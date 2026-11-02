"""Schema shared by the normal migration and isolated backup restoration."""
STATEMENTS = (
    '''CREATE TABLE stream_profiles (
        id VARCHAR(36) PRIMARY KEY NOT NULL,
        current_revision INTEGER NOT NULL CHECK (current_revision > 0),
        created_at VARCHAR(32) NOT NULL,
        updated_at VARCHAR(32) NOT NULL
    )''',
    '''CREATE TABLE stream_profile_revisions (
        profile_id VARCHAR(36) NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence > 0),
        config_json TEXT NOT NULL,
        created_at VARCHAR(32) NOT NULL,
        PRIMARY KEY (profile_id, sequence),
        FOREIGN KEY (profile_id) REFERENCES stream_profiles(id) ON DELETE RESTRICT
    )''',
    '''CREATE TRIGGER stream_profile_revisions_no_update BEFORE UPDATE ON stream_profile_revisions
        BEGIN SELECT RAISE(ABORT, 'stream profile history is immutable'); END''',
    '''CREATE TRIGGER stream_profile_revisions_no_delete BEFORE DELETE ON stream_profile_revisions
        BEGIN SELECT RAISE(ABORT, 'stream profile history is immutable'); END''',
)
