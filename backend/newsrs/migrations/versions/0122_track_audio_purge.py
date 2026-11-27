"""Record permanent WAV deletion independently from historical metadata."""
from alembic import op

from newsrs.catalog_deletion_schema import ensure_track_purge_column

revision = '0122_track_audio_purge'
down_revision = '0121_library_deletion'
branch_labels = None
depends_on = None


def upgrade():
    ensure_track_purge_column(op.get_bind().exec_driver_sql)


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql('SELECT 1 FROM music_artifacts WHERE audio_purge IS NOT NULL LIMIT 1').first():
        raise RuntimeError('Downgrading would lose the permanent deletion record.')
    op.drop_column('music_artifacts', 'audio_purge')
