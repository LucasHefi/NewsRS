"""Add recoverable requests for removing temporary VST3 snapshots."""
from alembic import op
from newsrs.agent_vst3_snapshot_delete_schema import STATEMENTS

revision='0099_vst3_snapshot_delete'
down_revision='0098_agent_engine_import'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_vst3_snapshot_delete_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_vst3_snapshot_delete_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard snapshot deletion requests or policy.')
    op.drop_index('ix_agent_vst3_snapshot_delete_status')
    op.drop_table('agent_vst3_snapshot_delete_requests')
    op.drop_table('agent_vst3_snapshot_delete_policy')
