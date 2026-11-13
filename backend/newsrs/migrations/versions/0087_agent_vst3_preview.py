"""Add bounded temporary VST3 preview requests."""
from alembic import op
from newsrs.agent_vst3_preview_schema import STATEMENTS
revision='0087_agent_vst3_preview'
down_revision='0086_agent_vst3_recovery'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_vst3_preview_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_vst3_preview_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard VST3 preview history or policy.')
    op.drop_index('ix_agent_vst3_preview_status');op.drop_table('agent_vst3_preview_requests');op.drop_table('agent_vst3_preview_policy')
