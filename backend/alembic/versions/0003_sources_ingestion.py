"""Week 5: data sources (PostgreSQL, MySQL, REST, Kafka), ingestion jobs / runs and Kafka stream metrics.

Revision ID: 0003_sources_ingestion
Revises: 0002_pipelines_quality
Create Date: 2026-11-04
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0003_sources_ingestion'
down_revision: str | None = '0002c_medallion_model'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table('data_sources',
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('connector_type', sa.String(length=32), nullable=False),
    sa.Column('category', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('config', JSON, nullable=False),
    sa.Column('secret_ciphertext', sa.Text(), nullable=True),
    sa.Column('owner_id', sa.String(length=32), nullable=True),
    sa.Column('last_tested_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_test_ok', sa.Boolean(), nullable=True),
    sa.Column('last_test_message', sa.Text(), nullable=True),
    sa.Column('last_sync_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    with op.batch_alter_table('data_sources', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_data_sources_status'), ['status'], unique=False)

    op.create_table('source_objects',
    sa.Column('source_id', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('object_type', sa.String(length=32), nullable=False),
    sa.Column('schema', JSON, nullable=False),
    sa.Column('schema_history', JSON, nullable=False),
    sa.Column('sample_rows', JSON, nullable=False),
    sa.Column('warnings', JSON, nullable=False),
    sa.Column('row_estimate', sa.BigInteger(), nullable=True),
    sa.Column('inferred_primary_key', JSON, nullable=False),
    sa.Column('inferred_timestamp_columns', JSON, nullable=False),
    sa.Column('profile', JSON, nullable=False),
    sa.Column('discovered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['source_id'], ['data_sources.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('source_objects', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_source_objects_source_id'), ['source_id'], unique=False)

    op.create_table('ingestion_jobs',
    sa.Column('source_id', sa.String(length=32), nullable=False),
    sa.Column('source_object_id', sa.String(length=32), nullable=True),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('mode', sa.String(length=16), nullable=False),
    sa.Column('schedule_interval_minutes', sa.Integer(), nullable=True),
    sa.Column('destination_name', sa.String(length=120), nullable=False),
    sa.Column('destination_dataset_id', sa.String(length=32), nullable=True),
    sa.Column('watermark_column', sa.String(length=120), nullable=True),
    sa.Column('watermark_value', sa.String(length=64), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('config', JSON, nullable=False),
    sa.Column('owner_id', sa.String(length=32), nullable=True),
    sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['destination_dataset_id'], ['datasets.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['source_id'], ['data_sources.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_object_id'], ['source_objects.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('ingestion_jobs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_ingestion_jobs_next_run_at'), ['next_run_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_ingestion_jobs_source_id'), ['source_id'], unique=False)

    op.create_table('ingestion_runs',
    sa.Column('job_id', sa.String(length=32), nullable=False),
    sa.Column('trigger', sa.String(length=16), nullable=False),
    sa.Column('dataset_version_id', sa.String(length=32), nullable=True),
    sa.Column('records_quarantined', sa.Integer(), nullable=True),
    sa.Column('quarantine_location', sa.Text(), nullable=True),
    sa.Column('watermark_from', sa.String(length=64), nullable=True),
    sa.Column('watermark_to', sa.String(length=64), nullable=True),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('queued_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('records_in', sa.Integer(), nullable=True),
    sa.Column('records_out', sa.Integer(), nullable=True),
    sa.Column('error_class', sa.String(length=64), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('retryable', sa.Boolean(), nullable=False),
    sa.Column('logs', JSON, nullable=False),
    sa.Column('attempt', sa.Integer(), nullable=False),
    sa.Column('retry_of_id', sa.String(length=32), nullable=True),
    sa.Column('correlation_id', sa.String(length=32), nullable=True),
    sa.Column('triggered_by_id', sa.String(length=32), nullable=True),
    sa.Column('cancel_requested', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['dataset_version_id'], ['dataset_versions.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['job_id'], ['ingestion_jobs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('ingestion_runs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_ingestion_runs_job_id'), ['job_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ingestion_runs_queued_at'), ['queued_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_ingestion_runs_status'), ['status'], unique=False)

    op.create_table('stream_metrics',
    sa.Column('ts', sa.DateTime(timezone=True), nullable=False),
    sa.Column('topic', sa.String(length=255), nullable=False),
    sa.Column('job_id', sa.String(length=32), nullable=True),
    sa.Column('partitions', sa.Integer(), nullable=False),
    sa.Column('end_offset', sa.BigInteger(), nullable=False),
    sa.Column('retained', sa.BigInteger(), nullable=True),
    sa.Column('committed_offset', sa.BigInteger(), nullable=True),
    sa.Column('lag', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.ForeignKeyConstraint(['job_id'], ['ingestion_jobs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('stream_metrics', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_stream_metrics_job_id'), ['job_id'], unique=False)
        batch_op.create_index('ix_stream_metrics_series', ['topic', 'job_id', 'ts'], unique=False)
        batch_op.create_index(batch_op.f('ix_stream_metrics_ts'), ['ts'], unique=False)

    with op.batch_alter_table('dataset_versions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ingestion_run_id', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('write_mode', sa.String(length=16), nullable=False, server_default='overwrite'))  # existing versions
        batch_op.add_column(sa.Column('rows_added', sa.BigInteger(), nullable=True))



def downgrade() -> None:
    with op.batch_alter_table('dataset_versions', schema=None) as batch_op:
        batch_op.drop_column('rows_added')
        batch_op.drop_column('write_mode')
        batch_op.drop_column('ingestion_run_id')

    with op.batch_alter_table('stream_metrics', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_stream_metrics_ts'))
        batch_op.drop_index('ix_stream_metrics_series')
        batch_op.drop_index(batch_op.f('ix_stream_metrics_job_id'))

    op.drop_table('stream_metrics')
    with op.batch_alter_table('ingestion_runs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_ingestion_runs_status'))
        batch_op.drop_index(batch_op.f('ix_ingestion_runs_queued_at'))
        batch_op.drop_index(batch_op.f('ix_ingestion_runs_job_id'))

    op.drop_table('ingestion_runs')
    with op.batch_alter_table('ingestion_jobs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_ingestion_jobs_source_id'))
        batch_op.drop_index(batch_op.f('ix_ingestion_jobs_next_run_at'))

    op.drop_table('ingestion_jobs')
    with op.batch_alter_table('source_objects', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_source_objects_source_id'))

    op.drop_table('source_objects')
    with op.batch_alter_table('data_sources', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_data_sources_status'))

    op.drop_table('data_sources')
