"""Provenance for editorial decisions made through the scoped agent API."""
STATEMENTS = (
    '''CREATE TABLE article_agent_decisions (
        decision_id VARCHAR(36) NOT NULL PRIMARY KEY,
        FOREIGN KEY (decision_id) REFERENCES article_decisions(id) ON DELETE RESTRICT
    )''',
)
