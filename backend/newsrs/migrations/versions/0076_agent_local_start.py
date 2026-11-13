"""Register one idle player and durable agent start requests."""
from alembic import op
from newsrs.agent_local_start_schema import STATEMENTS
revision='0076_agent_local_start'
down_revision='0075_agent_local_control'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_local_start_requests LIMIT 1').first():raise RuntimeError('Cannot discard local player start history.')
    op.drop_index('ix_agent_local_start_status')
    op.drop_table('agent_local_start_requests')
    op.drop_table('idle_player_presence')
    op.drop_table('idle_player_epoch')
