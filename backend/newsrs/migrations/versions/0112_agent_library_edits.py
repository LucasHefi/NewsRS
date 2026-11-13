"""Record recoverable style and set edits including unchanged requests."""
from alembic import op
from newsrs.agent_library_edit_schema import STATEMENTS
revision='0112_agent_library_edits'
down_revision='0111_local_player_buffering'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if any(db.exec_driver_sql(f'SELECT 1 FROM {table} LIMIT 1').first() for table in ('agent_style_edit_receipts','agent_set_edit_receipts')):
        raise RuntimeError('Cannot discard library edit receipts.')
    op.drop_table('agent_set_edit_receipts')
    op.drop_table('agent_style_edit_receipts')
