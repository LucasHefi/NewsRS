TABLES = ('music_styles', 'creation_sets')
LIBRARY_TABLES = ('music_artifacts', 'lyric_documents')


def deletion_columns(tables):
    return tuple(
        f'ALTER TABLE {table} ADD COLUMN deleted_at VARCHAR(32) CHECK(deleted_at IS NULL OR length(deleted_at) = 27)'
        for table in tables
    )


STATEMENTS = deletion_columns(TABLES)
LIBRARY_STATEMENTS = deletion_columns(LIBRARY_TABLES)


def ensure_deletion_columns(execute, tables, statements):
    for table, statement in zip(tables, statements, strict=True):
        if not execute("SELECT 1 FROM pragma_table_info(?) WHERE name='deleted_at'", (table,)).fetchone():
            execute(statement)


def ensure_track_purge_column(execute):
    if not execute("SELECT 1 FROM pragma_table_info('music_artifacts') WHERE name='audio_purge'").fetchone():
        execute("ALTER TABLE music_artifacts ADD COLUMN audio_purge VARCHAR(7) "
                "CHECK(audio_purge IS NULL OR (deleted_at IS NOT NULL AND audio_purge IN ('pending', 'done')))")
