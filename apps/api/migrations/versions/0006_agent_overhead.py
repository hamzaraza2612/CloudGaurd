"""agent overhead

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-06 19:18:49.633593
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('servers', sa.Column('agent_cpu_percent', sa.Float(), nullable=True))
    op.add_column('servers', sa.Column('agent_rss_bytes', sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column('servers', 'agent_rss_bytes')
    op.drop_column('servers', 'agent_cpu_percent')
