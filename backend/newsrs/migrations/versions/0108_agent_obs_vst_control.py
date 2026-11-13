"""Persist reviewed agent requests for OBS VST2 filter changes."""
from alembic import op
from newsrs.agent_obs_vst_control_schema import STATEMENTS
revision='0108_agent_obs_vst_control'
down_revision='0107_agent_job_cancellations'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    connection=op.get_bind()
    if connection.exec_driver_sql('SELECT 1 FROM agent_obs_vst_requests LIMIT 1').first() or connection.exec_driver_sql('SELECT 1 FROM agent_obs_vst_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard OBS VST2 review history or policy.')
    op.drop_index('ix_agent_obs_vst_requests_status',table_name='agent_obs_vst_requests')
    op.drop_table('agent_obs_vst_requests')
    op.drop_table('agent_obs_vst_policy')
