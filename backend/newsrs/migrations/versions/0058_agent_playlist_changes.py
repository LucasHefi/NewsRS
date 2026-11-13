"""Add recoverable agent playlist changes and confirmation policy."""
from alembic import op
from newsrs.agent_playlist_changes_schema import STATEMENTS
revision='0058_agent_playlist_changes'
down_revision='0057_agent_article_review'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    connection=op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_playlist_entry_policy LIMIT 1').first() or
        connection.exec_driver_sql('SELECT 1 FROM agent_playlist_entry_requests LIMIT 1').first()):
        raise RuntimeError('Cannot discard agent playlist requests or policy.')
    op.drop_index('ix_agent_playlist_entry_requests_status')
    op.drop_table('agent_playlist_entry_requests')
    op.drop_table('agent_playlist_entry_policy')
