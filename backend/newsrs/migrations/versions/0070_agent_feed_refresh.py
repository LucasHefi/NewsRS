"""Add reviewed one-shot agent RSS refreshes."""
from alembic import op
from newsrs.agent_feed_refresh_schema import STATEMENTS
revision='0070_agent_feed_refresh'
down_revision='0069_gpu_metrics'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_feed_refresh_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_feed_refresh_policy LIMIT 1').first():raise RuntimeError('Cannot discard feed refresh history or policy.')
    op.drop_index('ix_agent_feed_refresh_status')
    op.drop_table('agent_feed_refresh_requests')
    op.drop_table('agent_feed_refresh_policy')
