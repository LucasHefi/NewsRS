"""Remove styles and presets from the catalog without losing immutable revisions."""
from alembic import op

from newsrs.catalog_deletion_schema import STATEMENTS, TABLES, ensure_deletion_columns

revision = '0120_catalog_deletion'
down_revision = '0119_music_duration'
branch_labels = None
depends_on = None


def upgrade():
    ensure_deletion_columns(op.get_bind().exec_driver_sql, TABLES, STATEMENTS)


def downgrade():
    connection = op.get_bind()
    for table in ('music_styles', 'creation_sets'):
        if connection.exec_driver_sql(f'SELECT 1 FROM {table} WHERE deleted_at IS NOT NULL LIMIT 1').first():
            raise RuntimeError('Downgrading would restore deleted catalog items.')
    op.drop_column('creation_sets', 'deleted_at')
    op.drop_column('music_styles', 'deleted_at')
