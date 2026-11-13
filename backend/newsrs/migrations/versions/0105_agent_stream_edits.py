"""Persist recoverable agent stream profile edits."""
from alembic import op
from newsrs.agent_stream_edit_schema import STATEMENTS

revision = '0105_agent_stream_edits'
down_revision = '0104_agent_lyric_edits'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_stream_edit_receipts LIMIT 1').first():
        raise RuntimeError('Cannot discard agent stream edit receipts.')
    op.drop_table('agent_stream_edit_receipts')
