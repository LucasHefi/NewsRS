"""Add reviewed, durable VST3 scan requests."""
from alembic import op
from newsrs.agent_vst3_scan_schema import STATEMENTS
revision='0084_agent_vst3_scan'
down_revision='0083_agent_vst3_settings'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_vst3_scan_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_vst3_scan_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard VST3 scan history or policy.')
    op.drop_index('ix_agent_vst3_scan_status');op.drop_table('agent_vst3_scan_requests');op.drop_table('agent_vst3_scan_policy')
