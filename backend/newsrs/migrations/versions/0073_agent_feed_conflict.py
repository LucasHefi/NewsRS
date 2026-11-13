"""Add controlled agent decisions on ambiguous RSS observations."""
from alembic import op
from newsrs.agent_feed_conflict_schema import STATEMENTS
revision='0073_agent_feed_conflict'
down_revision='0072_agent_opml'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_feed_conflict_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_feed_conflict_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard agent conflict history or policy.')
    op.drop_index('ix_agent_feed_conflict_requests_status')
    op.drop_table('agent_feed_conflict_requests')
    op.drop_table('agent_feed_conflict_policy')
