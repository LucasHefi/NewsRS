"""Add the reviewed Suno catalog without changing existing styles."""
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from alembic import op
from sqlalchemy import text

from newsrs.suno_style_catalog import CATALOG

revision = '0123_suno_style_catalog'
down_revision = '0122_track_audio_purge'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    now = datetime.now(timezone.utc).isoformat()
    for index, item in enumerate(CATALOG):
        style_id = str(uuid5(NAMESPACE_URL, f'newsrs:suno-catalog:2026-11-26:{index}'))
        revision_id = str(uuid5(NAMESPACE_URL, f'newsrs:suno-catalog:2026-11-26:{index}:revision'))
        # Never replace a pre-existing style, including one deleted by its owner.
        if connection.execute(text('SELECT 1 FROM music_styles WHERE id = :id'), {'id': style_id}).first():
            continue
        connection.execute(text('INSERT INTO music_styles (id, created_at) VALUES (:id, :now)'),
                           {'id': style_id, 'now': now})
        connection.execute(text('''INSERT INTO music_style_revisions
            (id, style_id, sequence, name, description, instruction, enabled, created_at)
            VALUES (:id, :style_id, 1, :name, :description, :instruction, 1, :now)'''),
            {'id': revision_id, 'style_id': style_id, 'now': now, **item})


def downgrade():
    raise RuntimeError('Downgrading would discard the Suno style catalog and possibly user changes.')
