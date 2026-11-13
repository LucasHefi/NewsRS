"""Add independent agent OBS filter-dialog confirmation policy."""
from alembic import op
from newsrs.agent_obs_vst_dialog_schema import STATEMENTS
revision='0109_agent_obs_vst_dialog'
down_revision='0108_agent_obs_vst_control'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_obs_vst_dialog_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard OBS filter-dialog policy.')
    if op.get_bind().exec_driver_sql("SELECT 1 FROM agent_obs_vst_requests WHERE json_extract(input_json,'$.action')='open_dialog' LIMIT 1").first():
        raise RuntimeError('Cannot discard OBS filter-dialog request history.')
    op.drop_table('agent_obs_vst_dialog_policy')
