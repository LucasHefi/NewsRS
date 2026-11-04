"""Remember the optional YuE2 minimum semantic length per task.

Revision ID: 0043_yue_duration
Revises: 0042_alert_thresholds
"""
from alembic import op
import sqlalchemy as sa
from newsrs.yue_duration_schema import STATEMENT

revision = '0043_yue_duration'
down_revision = '0042_alert_thresholds'
branch_labels = None
depends_on = None

def upgrade():
    op.execute(STATEMENT)

def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM generation_jobs WHERE prevent_early_end != 0 LIMIT 1')).first():
        raise RuntimeError('Cannot discard the YuE2 duration option.')
    op.drop_column('generation_jobs', 'prevent_early_end')
