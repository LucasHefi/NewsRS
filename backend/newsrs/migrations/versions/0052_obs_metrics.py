"""Persist bounded read-only OBS and host samples."""
from alembic import op
from newsrs.obs_metrics_schema import STATEMENTS

revision = '0052_obs_metrics'
down_revision = '0051_music_styles'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM obs_metric_samples LIMIT 1').first():
        raise RuntimeError('Cannot discard OBS metric history.')
    op.drop_index('ix_obs_metric_samples_time')
    op.drop_table('obs_metric_samples')
