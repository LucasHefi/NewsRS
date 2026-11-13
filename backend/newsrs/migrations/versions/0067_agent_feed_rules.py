"""Add reviewed, recoverable agent selection rules for feeds."""
from alembic import op
from newsrs.agent_feed_rule_schema import STATEMENTS
revision='0067_agent_feed_rules'
down_revision='0066_agent_feed_updates'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_feed_rule_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_feed_rule_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard agent selection rule requests or policy.')
    op.drop_index('ix_agent_feed_rule_requests_status')
    op.drop_table('agent_feed_rule_requests')
    op.drop_table('agent_feed_rule_policy')
