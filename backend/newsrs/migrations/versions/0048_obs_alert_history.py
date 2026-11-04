"""Optional OBS observation and its content-free history.

Revision ID: 0048_obs_alert_history
Revises: 0047_agent_track_decisions
"""
from alembic import op
import sqlalchemy as sa
from newsrs.obs_alert_history_schema import STATEMENTS

revision = '0048_obs_alert_history'
down_revision = '0047_agent_track_decisions'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if (connection.execute(sa.text('SELECT 1 FROM obs_alert_monitor LIMIT 1')).first()
            or connection.execute(sa.text('SELECT 1 FROM obs_alert_events LIMIT 1')).first()):
        raise RuntimeError('Cannot discard OBS alert settings or history.')
    op.drop_table('obs_alert_events')
    op.drop_table('obs_alert_monitor')
