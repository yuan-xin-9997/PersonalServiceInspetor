"""Compatibility facade re-exporting models and the database wrapper."""

from .db.database import Database
from .db.models import (
    AIClient,
    AICredential,
    AIJob,
    AIRequest,
    AISecret,
    AuditEvent,
    Base,
    CheckResultRecord,
    CheckSetting,
    CheckState,
    Incident,
    InspectionSetting,
    MetricSample,
    TaskRun,
    UserPermission,
)

__all__ = [
    "AIClient",
    "AICredential",
    "AIJob",
    "AIRequest",
    "AISecret",
    "AuditEvent",
    "Base",
    "CheckResultRecord",
    "CheckSetting",
    "CheckState",
    "Database",
    "Incident",
    "InspectionSetting",
    "MetricSample",
    "TaskRun",
    "UserPermission",
]
