"""Immutable creation-set revisions, shared by migration and isolated restore."""
from newsrs.music_duration import ACE_MAX_DURATION, FULL_TEXT_DURATION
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


def rebuild_duration_constraint(execute, *, extended=True):
    create = STATEMENTS[1].replace("CREATE TABLE creation_set_revisions", "CREATE TABLE creation_set_revisions_new", 1)
    if extended:
        create = create.replace("duration_seconds BETWEEN 5 AND 120", f"duration_seconds BETWEEN 5 AND {FULL_TEXT_DURATION}")
        create = create.replace(
            "CHECK(model != 'acestep-v15-turbo' OR prevent_early_end=0),",
            f"CHECK(model != 'acestep-v15-turbo' OR (prevent_early_end=0 AND duration_seconds <= {ACE_MAX_DURATION})),"
            f" CHECK(duration_seconds != {FULL_TEXT_DURATION} OR prevent_early_end=0),",
        )
    # Two RESTRICT references point to this table. The replacement preserves
    # every primary key and must pass a full foreign-key check before commit.
    execute("PRAGMA defer_foreign_keys=ON")
    execute(create)
    execute("INSERT INTO creation_set_revisions_new SELECT * FROM creation_set_revisions")
    execute("DROP TABLE creation_set_revisions")
    execute("ALTER TABLE creation_set_revisions_new RENAME TO creation_set_revisions")
    for statement in STATEMENTS[2:4]:
        execute(statement)
    if execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Invalid references after rebuilding creation-set durations.")
    execute("PRAGMA defer_foreign_keys=OFF")
