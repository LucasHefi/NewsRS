"""Add optional GPU utilization and memory history."""
from alembic import op
from newsrs.gpu_metric_schema import STATEMENTS
revision='0069_gpu_metrics'
down_revision='0068_agent_prompt_imports'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM obs_metric_samples WHERE gpu_percent IS NOT NULL OR gpu_memory_percent IS NOT NULL LIMIT 1').first():
        raise RuntimeError('Cannot discard GPU observations.')
    op.drop_column('obs_metric_samples','gpu_memory_percent')
    op.drop_column('obs_metric_samples','gpu_percent')
