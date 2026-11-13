"""Add recoverable OBS video review requests."""
from alembic import op
from newsrs.agent_obs_video_review_schema import STATEMENTS
revision = '0060_agent_obs_video_review'
down_revision = '0059_agent_lyric_review'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    connection = op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_obs_video_policy LIMIT 1').first() or
        connection.exec_driver_sql('SELECT 1 FROM agent_obs_video_requests LIMIT 1').first()):
        raise RuntimeError('Cannot discard OBS video requests or policy.')
    op.drop_index('ix_agent_obs_video_requests_status')
    op.drop_table('agent_obs_video_requests')
    op.drop_table('agent_obs_video_policy')
