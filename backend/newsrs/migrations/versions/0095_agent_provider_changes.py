"""Add metadata-only credential change requests and policies."""
from alembic import op
from newsrs.agent_provider_changes_schema import STATEMENTS

revision = '0095_agent_provider_changes'
down_revision = '0094_agent_sessions'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS: op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_provider_change_requests LIMIT 1').first()
            or connection.exec_driver_sql('SELECT 1 FROM agent_provider_change_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard provider credential change requests or policy.')
    op.drop_index('ix_agent_provider_change_requests_status')
    op.drop_table('agent_provider_change_requests')
    op.drop_table('agent_provider_change_policy')
