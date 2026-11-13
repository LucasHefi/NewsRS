"""Add reviewable, durable YuE2 source changes."""
from alembic import op
from newsrs.agent_model_selection_schema import STATEMENTS
revision='0078_agent_model_selection'
down_revision='0077_agent_hls_control'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_model_selection_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_model_selection_policy LIMIT 1').first():raise RuntimeError('Cannot discard model selection history or policy.')
    op.drop_index('ix_agent_model_selection_status')
    op.drop_table('agent_model_selection_requests')
    op.drop_table('agent_model_selection_policy')
