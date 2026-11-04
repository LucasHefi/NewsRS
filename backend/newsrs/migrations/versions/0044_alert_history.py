"""Remember bounded alert observations.

Revision ID: 0044_alert_history
Revises: 0043_yue_duration
"""
from alembic import op
import sqlalchemy as sa
from newsrs.alert_history_schema import STATEMENTS

revision = '0044_alert_history'
down_revision = '0043_yue_duration'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)

def downgrade():
    if (op.get_bind().execute(sa.text('SELECT 1 FROM alert_events LIMIT 1')).first()
            or op.get_bind().execute(sa.text('SELECT 1 FROM alert_observation_state LIMIT 1')).first()):
        raise RuntimeError('Cannot discard alert history.')
    op.drop_table('alert_events')
    op.drop_table('alert_observation_state')
