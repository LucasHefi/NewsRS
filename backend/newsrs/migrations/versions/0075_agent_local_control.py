"""Add user-reviewed, one-shot local player commands."""
from alembic import op
from newsrs.agent_local_control_schema import STATEMENTS
revision='0075_agent_local_control'
down_revision='0074_local_player_report'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_local_control_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_local_control_policy LIMIT 1').first():raise RuntimeError('Cannot discard local player command history or policy.')
    op.drop_index('ix_agent_local_control_status')
    op.drop_table('agent_local_control_requests')
    op.drop_table('agent_local_control_policy')
