"""Track prompt metadata changes from every writer and agent receipts."""
STATEMENTS = (
    '''CREATE TABLE prompt_metadata_versions (
        prompt_id TEXT PRIMARY KEY REFERENCES prompt_templates(id) ON DELETE RESTRICT,
        version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 2147483647)
    )''',
    '''CREATE TRIGGER prompt_metadata_version_changed AFTER UPDATE OF name,enabled ON prompt_templates
    WHEN OLD.name IS NOT NEW.name OR OLD.enabled IS NOT NEW.enabled BEGIN
        INSERT INTO prompt_metadata_versions(prompt_id,version) VALUES(NEW.id,1)
        ON CONFLICT(prompt_id) DO UPDATE SET version=version+1;
    END''',
    '''CREATE TABLE agent_prompt_metadata_requests (
        id TEXT PRIMARY KEY, prompt_id TEXT NOT NULL REFERENCES prompt_templates(id) ON DELETE RESTRICT,
        expected_revision_id TEXT NOT NULL REFERENCES prompt_revisions(id) ON DELETE RESTRICT,
        expected_version INTEGER NOT NULL CHECK(expected_version BETWEEN 0 AND 2147483646),
        name TEXT NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        result_version INTEGER NOT NULL CHECK(result_version IN (expected_version,expected_version+1)), created_at TEXT NOT NULL
    )''',
)
