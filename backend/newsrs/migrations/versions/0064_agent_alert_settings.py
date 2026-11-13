"""Add durable receipts for agent alert-setting changes."""
from alembic import op
from newsrs.agent_alert_settings_schema import STATEMENTS
revision='0064_agent_alert_settings'
down_revision='0063_agent_obs_sync'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    connection=op.get_bind()
    if connection.exec_driver_sql('SELECT 1 FROM agent_alert_settings_requests LIMIT 1').first():
        raise RuntimeError('Cannot discard agent alert-setting receipts.')
    op.drop_table('agent_alert_settings_requests')
