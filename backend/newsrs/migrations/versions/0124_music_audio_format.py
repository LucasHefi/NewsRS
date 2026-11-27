"""Store the requested and published audio format."""
from alembic import op

from newsrs.music_encoding import ensure_audio_format_columns

revision = '0124_music_audio_format'
down_revision = '0123_suno_style_catalog'
branch_labels = None
depends_on = None


def upgrade():
    ensure_audio_format_columns(op.get_bind().exec_driver_sql)


def downgrade():
    connection = op.get_bind()
    for table in ('generation_jobs', 'music_artifacts'):
        if connection.exec_driver_sql(f"SELECT 1 FROM {table} WHERE audio_format != 'wav' LIMIT 1").first():
            raise RuntimeError('Downgrading would lose the compressed audio format.')
    op.drop_column('music_artifacts', 'audio_format')
    op.drop_column('generation_jobs', 'audio_format')
