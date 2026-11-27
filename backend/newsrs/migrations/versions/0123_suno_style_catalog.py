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
    connection.exec_driver_sql('CREATE TABLE IF NOT EXISTS suno_style_catalog_seeded (style_id VARCHAR(36) PRIMARY KEY)')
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
        connection.execute(text('INSERT INTO suno_style_catalog_seeded(style_id) VALUES (:id)'), {'id': style_id})


def downgrade():
    connection = op.get_bind()
    seeded = connection.execute(text('SELECT style_id FROM suno_style_catalog_seeded')).scalars().all()
    catalog_by_id = {
        str(uuid5(NAMESPACE_URL, f'newsrs:suno-catalog:2026-11-26:{index}')): item
        for index, item in enumerate(CATALOG)
    }
    for style_id in seeded:
        row = connection.execute(text('''SELECT s.deleted_at, r.id, r.sequence, r.name,
                r.description, r.instruction, r.enabled
            FROM music_styles s JOIN music_style_revisions r ON r.style_id = s.id
            WHERE s.id = :id ORDER BY r.sequence'''), {'id': style_id}).mappings().all()
        expected = catalog_by_id[style_id]
        if (len(row) != 1 or row[0]['deleted_at'] is not None or row[0]['sequence'] != 1 or
                row[0]['name'] != expected['name'] or row[0]['description'] != expected['description'] or
                row[0]['instruction'] != expected['instruction'] or row[0]['enabled'] != 1):
            raise RuntimeError('Cannot discard customized Suno catalog entries.')
        revision_id = row[0]['id']
        if (connection.execute(text('SELECT 1 FROM creation_set_revisions WHERE style_revision_id = :id LIMIT 1'),
                               {'id': revision_id}).first() or
                connection.execute(text('SELECT 1 FROM generation_jobs WHERE style_revision_id = :id LIMIT 1'),
                                   {'id': revision_id}).first()):
            raise RuntimeError('Cannot discard Suno catalog entries in use.')

    # The immutable-history trigger is temporarily removed while reversing the
    # rows created by this data migration, then restored for revision 0051's
    # downgrade to remove it in the normal migration order.
    connection.exec_driver_sql('DROP TRIGGER music_style_revisions_no_delete')
    for style_id in seeded:
        connection.execute(text('DELETE FROM music_style_revisions WHERE style_id = :id'), {'id': style_id})
        connection.execute(text('DELETE FROM music_styles WHERE id = :id'), {'id': style_id})
    connection.exec_driver_sql('''CREATE TRIGGER music_style_revisions_no_delete BEFORE DELETE ON music_style_revisions
        BEGIN SELECT RAISE(ABORT, 'music style revisions are immutable'); END''')
    connection.exec_driver_sql('DROP TABLE suno_style_catalog_seeded')
