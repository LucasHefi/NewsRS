"""Record content-free observations of the live audio bridge.

Revision ID: 0050_live_audio_alerts
Revises: 0049_agent_scene_revisions
"""
from alembic import op
import sqlalchemy as sa
from newsrs.live_alert_history_schema import STATEMENTS

revision = '0050_live_audio_alerts'
down_revision = '0049_agent_scene_revisions'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if (connection.execute(sa.text('SELECT 1 FROM live_alert_observation LIMIT 1')).first()
            or connection.execute(sa.text('SELECT 1 FROM live_alert_events LIMIT 1')).first()):
        raise RuntimeError('Cannot discard live audio alert history.')
    op.drop_table('live_alert_events')
    op.drop_table('live_alert_observation')
