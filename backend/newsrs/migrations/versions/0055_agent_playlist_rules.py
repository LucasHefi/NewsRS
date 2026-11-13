"""Add recoverable agent playlist-rule requests."""
from alembic import op
from newsrs.agent_playlist_rules_schema import STATEMENTS

revision = '0055_agent_playlist_rules'
down_revision = '0054_agent_reviews'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_playlist_rule_requests LIMIT 1').first() or
            connection.exec_driver_sql('SELECT 1 FROM agent_playlist_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard agent playlist policy or request history.')
    op.drop_index('ix_agent_playlist_rule_requests_status')
    op.drop_table('agent_playlist_rule_requests')
    op.drop_table('agent_playlist_policy')
