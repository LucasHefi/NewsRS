"""Add durable visual bridge agent requests and independent policies."""
from alembic import op
from newsrs.agent_visual_control_schema import STATEMENTS

revision = '0092_agent_visual_control'
down_revision = '0091_agent_model_license'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_visual_control_requests LIMIT 1').first()
            or connection.exec_driver_sql('SELECT 1 FROM agent_visual_control_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard visual bridge agent requests or policies.')
    op.drop_index('ix_agent_visual_control_status')
    op.drop_table('agent_visual_control_requests')
    op.drop_table('agent_visual_control_policy')
