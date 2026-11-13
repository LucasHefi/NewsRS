"""Store reviewed requests to create a scene in OBS."""
from alembic import op
from newsrs.agent_obs_scene_create_schema import STATEMENTS

revision = '0110_agent_obs_scene_create'
down_revision = '0109_agent_obs_vst_dialog'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql('SELECT 1 FROM agent_obs_scene_create_requests LIMIT 1').first():
        raise RuntimeError('Cannot discard OBS scene creation request history.')
    if connection.exec_driver_sql('SELECT 1 FROM agent_obs_scene_create_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard OBS scene creation policy.')
    op.drop_index('ix_agent_obs_scene_create_status', table_name='agent_obs_scene_create_requests')
    op.drop_table('agent_obs_scene_create_requests')
    op.drop_table('agent_obs_scene_create_policy')
