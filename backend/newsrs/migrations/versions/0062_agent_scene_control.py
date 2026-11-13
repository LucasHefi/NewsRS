"""Add durable agent scene control requests."""
from alembic import op
from newsrs.agent_scene_control_schema import STATEMENTS
revision='0062_agent_scene_control'
down_revision='0061_agent_stream_control'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    connection=op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_scene_control_policy LIMIT 1').first() or
        connection.exec_driver_sql('SELECT 1 FROM agent_scene_control_requests LIMIT 1').first()):
        raise RuntimeError('Cannot discard agent scene-control requests or policy.')
    op.drop_index('ix_agent_scene_control_requests_status')
    op.drop_table('agent_scene_control_requests')
    op.drop_table('agent_scene_control_policy')
