"""Import every model so `Base.metadata` is complete (Alembic, create_all in tests)."""
from app.models.analyst import Dashboard, Favorite, GlossaryTerm, Subscription
from app.models.analytics import MODEL_STAGES, AiConversation, AiMessage, Experiment, ModelVersion, SQLQuery
from app.models.data import IMPORT_STATUSES, LAYERS, Dataset, DatasetVersion, FileImport
from app.models.domains import DOMAIN_COLORS, Domain
from app.models.identity import AuditEvent, User
from app.models.pipelines import Notification, Pipeline, PipelineRun, PipelineVersion
from app.models.quality import DIMENSIONS, ISSUE_STATUSES, RULE_TYPES, QualityIssue, QualityResult, QualityRule
from app.models.sources import JOB_MODES, SOURCE_STATUSES, DataSource, IngestionJob, IngestionRun, SourceObject, StreamMetric
from app.models.warehouse import WarehousePublication

__all__ = [
    "WarehousePublication", "DOMAIN_COLORS", "Domain",
    "Dashboard", "Favorite", "GlossaryTerm", "Subscription",
    "MODEL_STAGES", "AiConversation", "AiMessage", "Experiment", "ModelVersion", "SQLQuery",
    "IMPORT_STATUSES", "LAYERS", "Dataset", "DatasetVersion", "FileImport",
    "AuditEvent", "User",
    "Notification", "Pipeline", "PipelineRun", "PipelineVersion",
    "DIMENSIONS", "ISSUE_STATUSES", "RULE_TYPES", "QualityIssue", "QualityResult", "QualityRule",
    "JOB_MODES", "SOURCE_STATUSES", "DataSource", "IngestionJob", "IngestionRun", "SourceObject", "StreamMetric",
]
