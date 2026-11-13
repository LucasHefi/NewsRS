"""User review for agent-created and edited visual scenes."""
from alembic import op
from newsrs.agent_scene_library_schema import STATEMENTS
revision='0103_agent_scene_library'
down_revision='0102_agent_library_creations'
branch_labels=None
depends_on=None
def upgrade():
    for statement in STATEMENTS: op.execute(statement)
def downgrade():
    conn=op.get_bind()
    if conn.exec_driver_sql('SELECT 1 FROM agent_scene_library_requests LIMIT 1').first() or conn.exec_driver_sql('SELECT 1 FROM agent_scene_library_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard scene review policy or requests.')
    op.drop_index('ix_agent_scene_library_requests_status',table_name='agent_scene_library_requests')
    op.drop_table('agent_scene_library_requests');op.drop_table('agent_scene_library_policy')
