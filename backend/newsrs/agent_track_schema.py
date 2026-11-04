"""Record editorial track decisions made through the scoped agent API."""

STATEMENTS = (
    '''CREATE TABLE track_agent_decisions (
        decision_id VARCHAR(36) NOT NULL PRIMARY KEY,
        FOREIGN KEY (decision_id) REFERENCES track_decisions(id) ON DELETE RESTRICT
    )''',
)
