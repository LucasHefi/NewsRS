"""Add independently reviewed source deletion and persistent receipts."""
from alembic import op
from newsrs.agent_feed_delete_schema import STATEMENTS
revision='0071_agent_feed_delete'
down_revision='0070_agent_feed_refresh'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_feed_delete_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_feed_delete_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard feed deletion history or policy.')
    op.drop_index('ix_agent_feed_delete_requests_status')
    op.drop_table('agent_feed_delete_requests')
    op.drop_table('agent_feed_delete_policy')
