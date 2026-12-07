"""Analyst workspace: dashboards, scheduled reports and alerts, favourites, saved query snapshots, AI answer feedback.

Revision ID: 0005_analyst_workspace
Revises: 0004_analytics
Create Date: 2026-11-18
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0005_analyst_workspace'
down_revision: str | None = '0004_analytics'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table('dashboards',
    sa.Column('title', sa.String(length=160), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('owner_id', sa.String(length=32), nullable=True),
    sa.Column('widgets', JSON, nullable=False, server_default='[]'),
    sa.Column('filters', JSON, nullable=False, server_default='[]'),
    sa.Column('refresh_minutes', sa.Integer(), nullable=True),
    sa.Column('shared', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('dashboards', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_dashboards_owner_id'), ['owner_id'], unique=False)

    op.create_table('favorites',
    sa.Column('user_id', sa.String(length=32), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('ref_id', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'kind', 'ref_id')
    )
    with op.batch_alter_table('favorites', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_favorites_user_id'), ['user_id'], unique=False)

    op.create_table('subscriptions',
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('title', sa.String(length=160), nullable=False),
    sa.Column('owner_id', sa.String(length=32), nullable=False),
    sa.Column('saved_query_id', sa.String(length=32), nullable=True),
    sa.Column('dashboard_id', sa.String(length=32), nullable=True),
    sa.Column('schedule', JSON, nullable=False, server_default='{}'),
    sa.Column('params', JSON, nullable=False, server_default='{}'),
    sa.Column('condition', JSON, nullable=True),
    sa.Column('channels', JSON, nullable=False, server_default='{}'),
    sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_status', sa.String(length=16), nullable=True),
    sa.Column('last_value', sa.String(length=200), nullable=True),
    sa.Column('triggered', sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column('history', JSON, nullable=False, server_default='[]'),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['dashboard_id'], ['dashboards.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['saved_query_id'], ['sql_queries.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('subscriptions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_subscriptions_next_run_at'), ['next_run_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_subscriptions_owner_id'), ['owner_id'], unique=False)

    with op.batch_alter_table('ai_messages', schema=None) as batch_op:
        batch_op.add_column(sa.Column('feedback', JSON, nullable=True))

    with op.batch_alter_table('sql_queries', schema=None) as batch_op:
        batch_op.add_column(sa.Column('last_result', JSON, nullable=True))
        batch_op.add_column(sa.Column('refreshed_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('refreshed_by', sa.String(length=160), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('sql_queries', schema=None) as batch_op:
        batch_op.drop_column('refreshed_by')
        batch_op.drop_column('refreshed_at')
        batch_op.drop_column('last_result')

    with op.batch_alter_table('ai_messages', schema=None) as batch_op:
        batch_op.drop_column('feedback')

    with op.batch_alter_table('subscriptions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_subscriptions_owner_id'))
        batch_op.drop_index(batch_op.f('ix_subscriptions_next_run_at'))

    op.drop_table('subscriptions')
    with op.batch_alter_table('favorites', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_favorites_user_id'))

    op.drop_table('favorites')
    with op.batch_alter_table('dashboards', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_dashboards_owner_id'))

    op.drop_table('dashboards')
