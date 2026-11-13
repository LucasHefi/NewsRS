"""Version every source configuration change and retain agent review requests."""
STATEMENTS = (
    '''CREATE TABLE feed_configuration_versions (
        feed_id TEXT PRIMARY KEY REFERENCES feeds(id) ON DELETE CASCADE,
        version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 2147483647)
    )''',
    '''CREATE TRIGGER feed_configuration_version_changed AFTER UPDATE OF title,url,enabled,refresh_interval_minutes ON feeds
    WHEN OLD.title IS NOT NEW.title OR OLD.url IS NOT NEW.url OR OLD.enabled IS NOT NEW.enabled OR OLD.refresh_interval_minutes IS NOT NEW.refresh_interval_minutes BEGIN
        INSERT INTO feed_configuration_versions(feed_id,version) VALUES(NEW.id,1)
        ON CONFLICT(feed_id) DO UPDATE SET version=version+1;
    END''',
    '''CREATE TABLE agent_feed_update_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_feed_update_requests (
        id TEXT PRIMARY KEY, feed_id TEXT NOT NULL,
        expected_version INTEGER NOT NULL CHECK(expected_version BETWEEN 0 AND 2147483646),
        expected_rule_revision INTEGER NOT NULL CHECK(expected_rule_revision BETWEEN 0 AND 2147483647),
        title TEXT NOT NULL, url TEXT NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        refresh_interval_minutes INTEGER CHECK(refresh_interval_minutes IS NULL OR refresh_interval_minutes BETWEEN 5 AND 1440),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 0 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')), result_version INTEGER,
        created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND result_version IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND result_version IS NULL AND resolved_at IS NOT NULL) OR
              (status='accepted' AND result_version IN (expected_version,expected_version+1) AND resolved_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_feed_update_requests_status ON agent_feed_update_requests(status,created_at,id)',
)
