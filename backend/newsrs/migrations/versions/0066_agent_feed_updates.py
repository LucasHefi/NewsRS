"""Add versioned, reviewable agent source updates."""
from alembic import op
from newsrs.agent_feed_update_schema import STATEMENTS
revision = '0066_agent_feed_updates'
down_revision = '0065_agent_feed_creations'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql('SELECT 1 FROM agent_feed_update_requests LIMIT 1').first() or connection.exec_driver_sql('SELECT 1 FROM agent_feed_update_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard agent source update requests or policy.')
    op.drop_index('ix_agent_feed_update_requests_status')
    op.drop_table('agent_feed_update_requests')
    op.drop_table('agent_feed_update_policy')
    op.execute('DROP TRIGGER feed_configuration_version_changed')
    op.drop_table('feed_configuration_versions')
