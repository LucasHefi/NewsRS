"""Add durable user-reviewed HLS bridge requests."""
from alembic import op
from newsrs.agent_hls_control_schema import STATEMENTS
revision='0077_agent_hls_control'
down_revision='0076_agent_local_start'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_hls_control_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_hls_control_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard HLS command history or policy.')
    op.drop_index('ix_agent_hls_control_status')
    op.drop_table('agent_hls_control_requests')
    op.drop_table('agent_hls_control_policy')
