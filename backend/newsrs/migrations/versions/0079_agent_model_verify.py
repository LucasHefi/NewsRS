"""Add durable agent model integrity checks."""
from alembic import op
from newsrs.agent_model_verify_schema import STATEMENTS
revision='0079_agent_model_verify'
down_revision='0078_agent_model_selection'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_model_verify_requests LIMIT 1').first():raise RuntimeError('Cannot discard model verification history.')
    op.drop_index('ix_agent_model_verify_status')
    op.drop_table('agent_model_verify_requests')
