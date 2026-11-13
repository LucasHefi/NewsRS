"""Add recoverable requests for one-shot VST3 live checks."""
from alembic import op
from newsrs.agent_vst3_live_check_schema import STATEMENTS

revision='0100_vst3_live_check'
down_revision='0099_vst3_snapshot_delete'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_vst3_live_check_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_vst3_live_check_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard VST3 live check requests or policy.')
    op.drop_index('ix_agent_vst3_live_check_status')
    op.drop_table('agent_vst3_live_check_requests')
    op.drop_table('agent_vst3_live_check_policy')
