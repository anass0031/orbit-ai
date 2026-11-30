"""Sources: pipelines may write into a database only when an engineer allows it.

Revision ID: 0003b_source_write_access
Revises: 0003_sources_ingestion
Create Date: 2026-11-18
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0003b_source_write_access'
down_revision: str | None = '0003_sources_ingestion'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('data_sources', schema=None) as batch_op:
        batch_op.add_column(sa.Column('write_enabled', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table('data_sources', schema=None) as batch_op:
        batch_op.drop_column('write_enabled')
