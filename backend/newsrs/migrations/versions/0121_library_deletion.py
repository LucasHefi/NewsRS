"""Remove tracks and lyrics from the library while retaining provenance."""
from alembic import op

from newsrs.catalog_deletion_schema import LIBRARY_STATEMENTS, LIBRARY_TABLES, ensure_deletion_columns

revision = '0121_library_deletion'
down_revision = '0120_catalog_deletion'
branch_labels = None
depends_on = None


def upgrade():
    ensure_deletion_columns(op.get_bind().exec_driver_sql, LIBRARY_TABLES, LIBRARY_STATEMENTS)


def downgrade():
    connection = op.get_bind()
    for table in LIBRARY_TABLES:
        if connection.exec_driver_sql(f'SELECT 1 FROM {table} WHERE deleted_at IS NOT NULL LIMIT 1').first():
            raise RuntimeError('Downgrading would restore deleted library items.')
    for table in LIBRARY_TABLES:
        op.drop_column(table, 'deleted_at')
