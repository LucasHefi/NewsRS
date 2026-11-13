"""Add controlled agent recovery of interrupted VST3 saves."""
from alembic import op
from newsrs.agent_vst3_recovery_schema import STATEMENTS
revision='0086_agent_vst3_recovery'
down_revision='0085_agent_vst3_render'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_vst3_recovery_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_vst3_recovery_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard VST3 recovery history or policy.')
    op.drop_index('ix_agent_vst3_recovery_status');op.drop_table('agent_vst3_recovery_requests');op.drop_table('agent_vst3_recovery_policy')
