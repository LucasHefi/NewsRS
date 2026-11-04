"""Persist user-defined alert thresholds.

Revision ID: 0042_alert_thresholds
Revises: 0041_access_events
"""
from alembic import op
import sqlalchemy as sa
from newsrs.alert_threshold_schema import STATEMENT

revision = '0042_alert_thresholds'
down_revision = '0041_access_events'
branch_labels = None
depends_on = None

def upgrade():
    op.execute(STATEMENT)

def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM alert_thresholds LIMIT 1')).first():
        raise RuntimeError('Cannot discard configured alert thresholds.')
    op.drop_table('alert_thresholds')
