"""Add immutable versioned music styles."""
from alembic import op
import sqlalchemy as sa
from newsrs.music_style_schema import STATEMENTS

revision = '0051_music_styles'
down_revision = '0050_live_audio_alerts'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM music_styles LIMIT 1')).first():
        raise RuntimeError('Cannot discard music styles.')
    op.drop_column('generation_jobs', 'style_revision_id')
    op.execute('DROP TRIGGER music_style_revisions_no_delete')
    op.execute('DROP TRIGGER music_style_revisions_no_update')
    op.drop_table('music_style_revisions')
    op.drop_table('music_styles')
