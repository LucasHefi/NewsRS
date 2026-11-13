"""Preserve idempotent agent source creation receipts."""
from alembic import op
from newsrs.agent_feed_create_schema import STATEMENTS
revision = '0065_agent_feed_creations'
down_revision = '0064_agent_alert_settings'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_feed_creations LIMIT 1').first():
        raise RuntimeError('Cannot discard agent source creation receipts.')
    op.drop_table('agent_feed_creations')
