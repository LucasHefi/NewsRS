"""Add durable targeted music-worker start requests."""
from alembic import op
from newsrs.agent_music_start_schema import STATEMENTS
revision='0080_agent_music_start'
down_revision='0079_agent_model_verify'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_music_start_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_music_start_policy LIMIT 1').first():raise RuntimeError('Cannot discard music start history or policy.')
    op.drop_index('ix_agent_music_start_status');op.drop_table('agent_music_start_requests');op.drop_table('agent_music_start_policy')
