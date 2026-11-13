"""Add versioned creation sets without changing historical jobs."""
from alembic import op
from newsrs.creation_set_schema import STATEMENTS

revision = '0053_creation_sets'
down_revision = '0052_obs_metrics'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS: op.execute(statement)


def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM creation_sets LIMIT 1').first():
        raise RuntimeError('Cannot discard creation sets.')
    op.drop_column('lyric_generations', 'creation_set_revision_id')
    op.drop_column('generation_jobs', 'creation_set_revision_id')
    op.execute('DROP TRIGGER creation_set_revisions_no_delete')
    op.execute('DROP TRIGGER creation_set_revisions_no_update')
    op.drop_table('creation_set_revisions')
    op.drop_table('creation_sets')
