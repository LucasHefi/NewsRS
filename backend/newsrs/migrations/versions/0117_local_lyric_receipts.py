"""Retain manual lyric mutation receipts."""
from alembic import op

from newsrs.local_lyric_receipt_schema import STATEMENTS

revision = '0117_local_lyric_receipts'
down_revision = '0116_agent_work_link_cleanup'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM local_lyric_receipts LIMIT 1').first():
        raise RuntimeError('Cannot discard local lyric receipts.')
    op.drop_table('local_lyric_receipts')
