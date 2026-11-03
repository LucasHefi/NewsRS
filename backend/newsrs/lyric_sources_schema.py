"""Additional immutable source links for AI lyric generation and its document."""

def _table(table, parent, foreign):
    return f'''CREATE TABLE {table} (
        id VARCHAR(36) PRIMARY KEY NOT NULL,
        {parent} VARCHAR(36) NOT NULL,
        position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 9),
        article_revision_id VARCHAR(36) NOT NULL,
        selection_decision_id VARCHAR(36) NOT NULL,
        source_title VARCHAR(300) NOT NULL,
        source_url VARCHAR(2048) NOT NULL,
        UNIQUE ({parent}, position), UNIQUE ({parent}, article_revision_id),
        FOREIGN KEY ({parent}) REFERENCES {foreign}(id) ON DELETE RESTRICT,
        FOREIGN KEY (article_revision_id) REFERENCES article_revisions(id) ON DELETE RESTRICT,
        FOREIGN KEY (selection_decision_id) REFERENCES article_decisions(id) ON DELETE RESTRICT
    )'''


def _trigger(table, event):
    return f'''CREATE TRIGGER {table}_valid_{event.lower()} BEFORE {event} ON {table}
        WHEN NOT EXISTS (SELECT 1 FROM article_decisions d WHERE d.id=NEW.selection_decision_id
                         AND d.revision_id=NEW.article_revision_id AND d.decision='selected')
        BEGIN SELECT RAISE(ABORT, 'source decision does not match selected revision'); END'''


STATEMENTS = [
    _table('lyric_generation_sources', 'generation_id', 'lyric_generations'),
    _table('lyric_document_sources', 'document_id', 'lyric_documents'),
    *[_trigger(table, event) for table in ('lyric_generation_sources', 'lyric_document_sources')
      for event in ('INSERT', 'UPDATE')],
]
