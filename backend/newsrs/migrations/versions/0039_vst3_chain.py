"""Permit bounded, approval-fenced VST3 ancestry without changing tables.

Revision ID: 0039_vst3_chain
Revises: 0038_agent_decisions
"""
from alembic import op
import sqlalchemy as sa

revision = '0039_vst3_chain'
down_revision = '0038_agent_decisions'
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    bind = op.get_bind()
    for table in ('vst3_derivations', 'vst3_publications'):
        if bind.execute(sa.text(f'''SELECT 1 FROM {table} d
            JOIN music_artifacts a ON a.id=d.source_artifact_id
            JOIN generation_jobs j ON j.id=a.job_id WHERE j.engine='vst3' LIMIT 1''')).first():
            raise RuntimeError('Cannot downgrade while chained VST3 copies or publications exist.')
