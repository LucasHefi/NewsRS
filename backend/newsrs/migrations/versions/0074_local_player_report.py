"""Add transient browser-local playback status."""
from alembic import op
from newsrs.local_player_report_schema import STATEMENTS
revision='0074_local_player_report'
down_revision='0073_agent_feed_conflict'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    op.drop_table('local_player_report')
