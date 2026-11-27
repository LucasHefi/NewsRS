"""Resume a song from its most recent production checkpoint."""
from alembic import op

from newsrs.song_wizard_schema import STATEMENT

revision = '0118_song_wizard'
down_revision = '0117_local_lyric_receipts'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(STATEMENT)


def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM song_wizard_runs LIMIT 1').first():
        raise RuntimeError('Cannot discard song wizard runs.')
    op.drop_table('song_wizard_runs')
