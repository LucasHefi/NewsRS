"""Immutable creation-set revisions, shared by migration and isolated restore."""
STATEMENTS = (
    '''CREATE TABLE creation_sets (id VARCHAR(36) NOT NULL PRIMARY KEY, created_at VARCHAR(32) NOT NULL)''',
    '''CREATE TABLE creation_set_revisions (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        set_id VARCHAR(36) NOT NULL REFERENCES creation_sets(id) ON DELETE RESTRICT,
        sequence INTEGER NOT NULL CHECK(sequence > 0),
        name VARCHAR(160) NOT NULL CHECK(length(name) BETWEEN 1 AND 160),
        description VARCHAR(1000) NOT NULL CHECK(length(description) <= 1000),
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        prompt_revision_id VARCHAR(36) NOT NULL REFERENCES prompt_revisions(id) ON DELETE RESTRICT,
        style_revision_id VARCHAR(36) NOT NULL REFERENCES music_style_revisions(id) ON DELETE RESTRICT,
        lyric_style VARCHAR(500) NOT NULL CHECK(length(lyric_style) <= 500),
        output_limit INTEGER NOT NULL CHECK(output_limit BETWEEN 16 AND 8192),
        timeout_seconds INTEGER NOT NULL CHECK(timeout_seconds BETWEEN 1 AND 120),
        model VARCHAR(32) NOT NULL CHECK(model IN ('yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k','acestep-v15-turbo')),
        duration_seconds INTEGER NOT NULL CHECK(duration_seconds BETWEEN 5 AND 120),
        steps INTEGER NOT NULL CHECK(steps BETWEEN 1 AND 64),
        seed INTEGER NOT NULL CHECK(seed BETWEEN 0 AND 2147483647),
        prevent_early_end INTEGER NOT NULL CHECK(prevent_early_end IN (0,1)),
        created_at VARCHAR(32) NOT NULL,
        CHECK(model != 'acestep-v15-turbo' OR prevent_early_end=0),
        UNIQUE(set_id, sequence)
    )''',
    '''CREATE TRIGGER creation_set_revisions_no_update BEFORE UPDATE ON creation_set_revisions
        BEGIN SELECT RAISE(ABORT, 'creation set revisions are immutable'); END''',
    '''CREATE TRIGGER creation_set_revisions_no_delete BEFORE DELETE ON creation_set_revisions
        BEGIN SELECT RAISE(ABORT, 'creation set revisions are immutable'); END''',
    '''ALTER TABLE generation_jobs ADD COLUMN creation_set_revision_id VARCHAR(36)
        REFERENCES creation_set_revisions(id) ON DELETE RESTRICT''',
    '''ALTER TABLE lyric_generations ADD COLUMN creation_set_revision_id VARCHAR(36)
        REFERENCES creation_set_revisions(id) ON DELETE RESTRICT''',
)
