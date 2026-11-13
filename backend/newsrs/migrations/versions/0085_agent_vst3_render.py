"""Add durable user-controlled VST3 render requests."""
from alembic import op
from newsrs.agent_vst3_render_schema import STATEMENTS
revision='0085_agent_vst3_render'
down_revision='0084_agent_vst3_scan'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_vst3_render_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_vst3_render_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard VST3 render history or policy.')
    op.drop_index('ix_agent_vst3_render_status');op.drop_table('agent_vst3_render_requests');op.drop_table('agent_vst3_render_policy')
