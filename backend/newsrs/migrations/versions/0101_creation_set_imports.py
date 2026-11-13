"""Preserve source archives and durable creation-set import receipts."""
from alembic import op
from newsrs.creation_set_import_schema import STATEMENTS

revision='0101_creation_set_imports'
down_revision='0100_vst3_live_check'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM creation_set_imports LIMIT 1').first():
        raise RuntimeError('Cannot discard creation set import provenance.')
    op.execute('DROP TRIGGER creation_set_imports_no_update')
    op.execute('DROP TRIGGER creation_set_imports_no_delete')
    op.drop_table('creation_set_imports')
