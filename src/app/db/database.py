"""Database engine wrapper and convenience re-exports of all ORM models."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from .models import (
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


class Database:
    def __init__(self, url: str):
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        self.engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True)
        self.session_factory = sessionmaker(self.engine, expire_on_commit=False)

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)

    def ready(self) -> bool:
        try:
            with self.engine.connect() as connection:
                connection.exec_driver_sql("SELECT 1")
            return True
        except Exception:
            return False

    @contextmanager
    def session(self) -> Generator[Session, None, None]:
        session = self.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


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
