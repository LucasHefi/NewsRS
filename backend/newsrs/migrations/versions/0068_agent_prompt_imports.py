"""Add durable agent prompt import receipts."""
from alembic import op
from newsrs.agent_prompt_transfer_schema import STATEMENTS
revision='0068_agent_prompt_imports'
down_revision='0067_agent_feed_rules'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_prompt_imports LIMIT 1').first():raise RuntimeError('Cannot discard prompt import receipts.')
    op.drop_table('agent_prompt_imports')
