"""Warehouse: history of the publications of the Gold star schema.

Revision ID: 0003c_warehouse
Revises: 0003b_source_write_access
Create Date: 2026-11-18
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0003c_warehouse'
down_revision: str | None = '0003b_source_write_access'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table('warehouse_publications',
    sa.Column('pipeline_id', sa.String(length=32), nullable=True),
    sa.Column('pipeline_name', sa.String(length=160), nullable=True),
    sa.Column('run_id', sa.String(length=32), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False, server_default='running'),
    sa.Column('tables', JSON, nullable=False, server_default='[]'),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('warehouse_publications', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_warehouse_publications_pipeline_id'), ['pipeline_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_warehouse_publications_started_at'), ['started_at'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('warehouse_publications', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_warehouse_publications_started_at'))
        batch_op.drop_index(batch_op.f('ix_warehouse_publications_pipeline_id'))

    op.drop_table('warehouse_publications')
