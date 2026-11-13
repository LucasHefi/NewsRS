"""Add recoverable requests for reviewed partial model file discard."""
from alembic import op
from newsrs.agent_model_partial_discard_schema import STATEMENTS

revision='0097_model_partial_discard'
down_revision='0096_manual_transfer_cancel'
branch_labels=None
depends_on=None


def upgrade():
    for statement in STATEMENTS:op.execute(statement)


def downgrade():
    connection=op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_model_partial_discard_requests LIMIT 1').first()
            or connection.exec_driver_sql('SELECT 1 FROM agent_model_partial_discard_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard model partial removal requests or policy.')
    op.drop_index('ix_agent_model_partial_discard_status')
    op.drop_table('agent_model_partial_discard_requests')
    op.drop_table('agent_model_partial_discard_policy')
