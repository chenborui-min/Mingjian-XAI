from contextlib import contextmanager
from functools import lru_cache
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from mingjian.common import now
from mingjian.config import settings


class Base(DeclarativeBase):
    pass


def uid() -> str:
    return str(uuid4())


class Identity:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    created_at: Mapped[str] = mapped_column(String(32), default=now, index=True)


class User(Identity, Base):
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(String(60), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(24))


class LoginSession(Identity, Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    csrf_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[float] = mapped_column(Float)


class Dataset(Identity, Base):
    __tablename__ = "datasets"
    key: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    task: Mapped[str] = mapped_column(String(40))
    path: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64))
    profile: Mapped[dict[str, Any]] = mapped_column(JSON)


class Model(Identity, Base):
    __tablename__ = "models"
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    family: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(160))
    state: Mapped[str] = mapped_column(String(24), default="candidate")
    path: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON)


class Release(Identity, Base):
    __tablename__ = "releases"
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id"))
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    validation: Mapped[dict[str, Any]] = mapped_column(JSON)


class ActiveRelease(Base):
    __tablename__ = "active_releases"
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), primary_key=True)
    release_id: Mapped[str] = mapped_column(ForeignKey("releases.id"))


class Case(Identity, Base):
    __tablename__ = "cases"
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(160))
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input: Mapped[dict[str, Any]] = mapped_column(JSON)
    input_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(30), default="validated")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("cases.id"), nullable=True)


class Prediction(Identity, Base):
    __tablename__ = "predictions"
    __table_args__ = (UniqueConstraint("case_id", "model_id"),)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id"))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot_hash: Mapped[str] = mapped_column(String(64))


class Job(Identity, Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("actor_id", "kind", "idempotency_key"),)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    idempotency_key: Mapped[str] = mapped_column(String(120))
    payload_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    stage: Mapped[str] = mapped_column(String(160), default="等待计算")
    progress: Mapped[float] = mapped_column(Float, default=0)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    attempt_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    heartbeat: Mapped[float | None] = mapped_column(Float, nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Outbox(Identity, Base):
    __tablename__ = "outbox"
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), unique=True)
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    delivered_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class Evidence(Identity, Base):
    __tablename__ = "evidence"
    prediction_id: Mapped[str] = mapped_column(ForeignKey("predictions.id"), index=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), unique=True)
    kind: Mapped[str] = mapped_column(String(30))
    cache_key: Mapped[str] = mapped_column(String(64), index=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    checksum: Mapped[str] = mapped_column(String(64))


class Review(Identity, Base):
    __tablename__ = "reviews"
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    prediction_id: Mapped[str] = mapped_column(ForeignKey("predictions.id"))
    actor_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    decision: Mapped[str] = mapped_column(String(30))
    comment: Mapped[str] = mapped_column(Text)


class AuditEvent(Identity, Base):
    __tablename__ = "audit_events"
    case_id: Mapped[str | None] = mapped_column(ForeignKey("cases.id"), nullable=True, index=True)
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(60))
    data: Mapped[dict[str, Any]] = mapped_column(JSON)


class Experiment(Identity, Base):
    __tablename__ = "experiments"
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"))
    kind: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(30))
    path: Mapped[str] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON)


class Policy(Identity, Base):
    __tablename__ = "policies"
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id"), index=True)
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.id"))
    state: Mapped[str] = mapped_column(String(24), default="candidate")
    path: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON)


class ActivePolicy(Base):
    __tablename__ = "active_policies"
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id"), primary_key=True)
    policy_id: Mapped[str] = mapped_column(ForeignKey("policies.id"))


Index("ix_jobs_claim", Job.state, Job.created_at)


@lru_cache
def engine():
    url = settings().resolved_database_url
    options: dict[str, Any] = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        options["connect_args"] = {"check_same_thread": False, "timeout": 30}
    result = create_engine(url, **options)
    if url.startswith("sqlite"):

        @event.listens_for(result, "connect")
        def configure(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA busy_timeout=30000")

    return result


@contextmanager
def transaction():
    with Session(engine(), expire_on_commit=False) as session:
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise


def init_db() -> None:
    Base.metadata.create_all(engine())
