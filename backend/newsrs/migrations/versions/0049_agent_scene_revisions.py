"""Record agent origin of scene revisions.

Revision ID: 0049_agent_scene_revisions
Revises: 0048_obs_alert_history
"""
from alembic import op
import sqlalchemy as sa
from newsrs.agent_scene_schema import STATEMENTS

revision = '0049_agent_scene_revisions'
down_revision = '0048_obs_alert_history'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM visual_scene_agent_revisions LIMIT 1')).first():
        raise RuntimeError('Cannot discard scene provenance.')
    op.execute('DROP TRIGGER visual_scene_agent_revisions_no_delete')
    op.execute('DROP TRIGGER visual_scene_agent_revisions_no_update')
    op.drop_table('visual_scene_agent_revisions')
