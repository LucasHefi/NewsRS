"""Schema for the outcome of the last complete RSS/Atom refresh."""
STATEMENT = '''ALTER TABLE feeds ADD COLUMN last_refresh_conflicts INTEGER
    CONSTRAINT ck_feeds_last_refresh_conflicts CHECK (last_refresh_conflicts IS NULL OR last_refresh_conflicts >= 0)'''
