"""Record queue events issued through the explicitly scoped agent API."""

STATEMENTS = (
    '''CREATE TABLE generation_job_agent_events (
        event_id VARCHAR(36) NOT NULL PRIMARY KEY,
        FOREIGN KEY (event_id) REFERENCES generation_job_events(id) ON DELETE RESTRICT
    )''',
)
