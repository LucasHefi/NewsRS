"""Keep the feed item image on its source article."""
from alembic import op
import sqlalchemy as sa

revision = '0125_article_images'
down_revision = '0124_music_audio_format'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if not connection.exec_driver_sql("SELECT 1 FROM pragma_table_info('articles') WHERE name='image_url'").first():
        op.add_column('articles', sa.Column('image_url', sa.String(2048), nullable=True))
    op.execute('UPDATE feeds SET etag = NULL, last_modified = NULL')


def downgrade():
    op.drop_column('articles', 'image_url')
