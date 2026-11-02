"""Add transient playback reports for the visual output.

Revision ID: 0018_playback_report
Revises: 0017_playback_lease
"""
from alembic import op
from newsrs.playback_report_schema import STATEMENTS

revision = '0018_playback_report'
down_revision = '0017_playback_lease'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    op.drop_column('playlist_playback_lease', 'reported_at')
    op.drop_column('playlist_playback_lease', 'reported_entry_id')
