"""Recoverable agent style and set creations."""
from alembic import op
from newsrs.agent_library_creation_schema import STATEMENTS

revision = '0102_agent_library_creations'
down_revision = '0101_creation_set_imports'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_library_creations LIMIT 1').first():
        raise RuntimeError('Cannot discard agent creation receipts.')
    op.execute('DROP TRIGGER agent_library_creations_no_update')
    op.execute('DROP TRIGGER agent_library_creations_no_delete')
    op.drop_table('agent_library_creations')
