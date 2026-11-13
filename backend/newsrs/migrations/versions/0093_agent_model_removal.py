"""Add recoverable managed model removal requests."""
from alembic import op
from newsrs.agent_model_removal_schema import STATEMENTS

revision = '0093_agent_model_removal'
down_revision = '0092_agent_visual_control'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS: op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_model_removal_requests LIMIT 1').first()
            or connection.exec_driver_sql('SELECT 1 FROM agent_model_removal_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard managed model removal requests or policy.')
    op.drop_index('ix_agent_model_removal_status')
    op.drop_table('agent_model_removal_requests')
    op.drop_table('agent_model_removal_policy')
