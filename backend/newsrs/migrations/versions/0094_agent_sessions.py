"""Add durable browser-mediated agent session requests."""
from alembic import op
from newsrs.agent_sessions_schema import STATEMENTS

revision = '0094_agent_sessions'
down_revision = '0093_agent_model_removal'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS: op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_session_requests LIMIT 1').first()
            or connection.exec_driver_sql('SELECT 1 FROM agent_session_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard agent session requests or policy.')
    op.drop_index('ix_agent_session_requests_status')
    op.drop_table('agent_session_requests')
    op.drop_table('agent_session_policy')
