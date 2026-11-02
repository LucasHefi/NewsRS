"""Save the transition for each immutable scene revision.

Revision ID: 0019_visual_transition
Revises: 0018_playback_report
"""
from alembic import op
from newsrs.visual_transition_schema import STATEMENTS

revision = '0019_visual_transition'
down_revision = '0018_playback_report'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    op.drop_column('visual_scene_revisions', 'transition')
