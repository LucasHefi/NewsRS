"""Persist recoverable agent lyric edits."""
from alembic import op
from newsrs.agent_lyric_edit_schema import STATEMENTS

revision = '0104_agent_lyric_edits'
down_revision = '0103_agent_scene_library'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_lyric_edit_receipts LIMIT 1').first():
        raise RuntimeError('Cannot discard agent lyric edit receipts.')
    op.drop_table('agent_lyric_edit_receipts')
