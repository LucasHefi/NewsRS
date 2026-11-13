"""Add recoverable cancellation of observed manual model transfers."""
from alembic import op
from newsrs.agent_manual_transfer_cancel_schema import STATEMENTS

revision='0096_manual_transfer_cancel'
down_revision='0095_agent_provider_changes'
branch_labels=None
depends_on=None


def upgrade():
    for statement in STATEMENTS:op.execute(statement)


def downgrade():
    connection=op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_manual_transfer_cancel_requests LIMIT 1').first()
            or connection.exec_driver_sql('SELECT 1 FROM agent_manual_transfer_cancel_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard manual transfer cancellation requests or policy.')
    op.drop_index('ix_agent_manual_transfer_cancel_status')
    op.drop_table('agent_manual_transfer_cancel_requests')
    op.drop_table('agent_manual_transfer_cancel_policy')
