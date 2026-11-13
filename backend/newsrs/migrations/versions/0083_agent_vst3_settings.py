"""Track idempotent changes to stored VST3 presets."""
from alembic import op
from newsrs.agent_vst3_settings_schema import STATEMENTS
revision='0083_agent_vst3_settings'
down_revision='0082_agent_visual_delete'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_vst3_setting_requests LIMIT 1').first():
        raise RuntimeError('Cannot discard VST3 agent request history.')
    op.drop_index('ix_agent_vst3_setting_requests_created')
    op.drop_table('agent_vst3_setting_requests')
