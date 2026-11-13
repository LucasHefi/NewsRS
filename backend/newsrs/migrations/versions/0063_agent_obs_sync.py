"""Add durable agent OBS playlist sync requests."""
from alembic import op
from newsrs.agent_obs_sync_schema import STATEMENTS
revision='0063_agent_obs_sync'
down_revision='0062_agent_scene_control'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    connection=op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_obs_sync_policy LIMIT 1').first() or
        connection.exec_driver_sql('SELECT 1 FROM agent_obs_sync_requests LIMIT 1').first()):
        raise RuntimeError('Cannot discard agent OBS sync requests or policy.')
    op.drop_index('ix_agent_obs_sync_requests_status')
    op.drop_table('agent_obs_sync_requests')
    op.drop_table('agent_obs_sync_policy')
