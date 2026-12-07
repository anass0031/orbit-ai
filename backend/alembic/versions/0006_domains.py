"""Data domains: business groups of related Bronze, Silver and Gold datasets.

Revision ID: 0006_domains
Revises: 0005_analyst_workspace
Create Date: 2026-12-07
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0006_domains'
down_revision: str | None = '0005_analyst_workspace'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('domains',
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('color', sa.String(length=16), nullable=False, server_default='purple'),
    sa.Column('owner_id', sa.String(length=32), nullable=True),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    with op.batch_alter_table('datasets', schema=None) as batch_op:
        batch_op.add_column(sa.Column('domain_id', sa.String(length=32), nullable=True))
        batch_op.create_index(batch_op.f('ix_datasets_domain_id'), ['domain_id'], unique=False)
        batch_op.create_foreign_key('fk_datasets_domain_id', 'domains', ['domain_id'], ['id'], ondelete='SET NULL')
    with op.batch_alter_table('data_sources', schema=None) as batch_op:
        batch_op.add_column(sa.Column('domain_id', sa.String(length=32), nullable=True))
        batch_op.create_foreign_key('fk_data_sources_domain_id', 'domains', ['domain_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    with op.batch_alter_table('data_sources', schema=None) as batch_op:
        batch_op.drop_constraint('fk_data_sources_domain_id', type_='foreignkey')
        batch_op.drop_column('domain_id')
    with op.batch_alter_table('datasets', schema=None) as batch_op:
        batch_op.drop_constraint('fk_datasets_domain_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_datasets_domain_id'))
        batch_op.drop_column('domain_id')
    op.drop_table('domains')
