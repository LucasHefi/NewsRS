"""Add an optional transient observation of local media buffering."""
from alembic import op

revision = '0111_local_player_buffering'
down_revision = '0110_agent_obs_scene_create'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('ALTER TABLE local_player_report ADD COLUMN buffering INTEGER CHECK (buffering IS NULL OR buffering IN (0,1))')


def downgrade():
    op.drop_column('local_player_report', 'buffering')
