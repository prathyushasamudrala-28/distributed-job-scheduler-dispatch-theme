import uuid
import enum
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy import Index, UniqueConstraint

from app.extensions import db


def gen_uuid():
    return str(uuid.uuid4())


def utcnow():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class JobType(str, enum.Enum):
    IMMEDIATE = "immediate"
    DELAYED = "delayed"
    SCHEDULED = "scheduled"
    RECURRING = "recurring"
    BATCH = "batch"


class JobStatus(str, enum.Enum):
    QUEUED = "queued"
    SCHEDULED = "scheduled"
    CLAIMED = "claimed"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"          # failed this attempt, awaiting retry
    DEAD_LETTER = "dead_letter"  # permanently failed
    CANCELLED = "cancelled"


class RetryStrategy(str, enum.Enum):
    FIXED = "fixed"
    LINEAR = "linear"
    EXPONENTIAL = "exponential"


class WorkerStatus(str, enum.Enum):
    ACTIVE = "active"
    IDLE = "idle"
    DEAD = "dead"


class OrgRole(str, enum.Enum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


class LogLevel(str, enum.Enum):
    DEBUG = "debug"
    INFO = "info"
    WARN = "warn"
    ERROR = "error"


# ---------------------------------------------------------------------------
# Users & Organizations
# ---------------------------------------------------------------------------

class User(db.Model):
    __tablename__ = "users"

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    memberships = db.relationship("OrganizationMember", back_populates="user", cascade="all, delete-orphan")


class Organization(db.Model):
    __tablename__ = "organizations"

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    name = db.Column(db.String(255), nullable=False)
    owner_id = db.Column(UUID(as_uuid=False), db.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    members = db.relationship("OrganizationMember", back_populates="organization", cascade="all, delete-orphan")
    projects = db.relationship("Project", back_populates="organization", cascade="all, delete-orphan")


class OrganizationMember(db.Model):
    """Join table enabling RBAC (bonus feature) between users and orgs."""
    __tablename__ = "organization_members"
    __table_args__ = (UniqueConstraint("org_id", "user_id", name="uq_org_user"),)

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    org_id = db.Column(UUID(as_uuid=False), db.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(UUID(as_uuid=False), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = db.Column(db.Enum(OrgRole), default=OrgRole.MEMBER, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    organization = db.relationship("Organization", back_populates="members")
    user = db.relationship("User", back_populates="memberships")


class Project(db.Model):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_project_name_per_org"),)

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    org_id = db.Column(UUID(as_uuid=False), db.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    api_key = db.Column(db.String(64), unique=True, nullable=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    organization = db.relationship("Organization", back_populates="projects")
    queues = db.relationship("Queue", back_populates="project", cascade="all, delete-orphan")


# ---------------------------------------------------------------------------
# Retry Policies & Queues
# ---------------------------------------------------------------------------

class RetryPolicy(db.Model):
    __tablename__ = "retry_policies"

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    project_id = db.Column(UUID(as_uuid=False), db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    strategy = db.Column(db.Enum(RetryStrategy), nullable=False, default=RetryStrategy.EXPONENTIAL)
    base_delay_seconds = db.Column(db.Integer, nullable=False, default=5)
    max_delay_seconds = db.Column(db.Integer, nullable=False, default=3600)
    max_retries = db.Column(db.Integer, nullable=False, default=5)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    queues = db.relationship("Queue", back_populates="retry_policy")

    def compute_delay(self, attempt_number: int) -> int:
        """attempt_number is 1-indexed (this will be the Nth retry)."""
        if self.strategy == RetryStrategy.FIXED:
            delay = self.base_delay_seconds
        elif self.strategy == RetryStrategy.LINEAR:
            delay = self.base_delay_seconds * attempt_number
        else:  # EXPONENTIAL
            delay = self.base_delay_seconds * (2 ** (attempt_number - 1))
        return min(delay, self.max_delay_seconds)


class Queue(db.Model):
    __tablename__ = "queues"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_queue_name_per_project"),
        Index("ix_queue_project_paused", "project_id", "is_paused"),
    )

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    project_id = db.Column(UUID(as_uuid=False), db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    priority = db.Column(db.Integer, nullable=False, default=0)  # higher = more important
    concurrency_limit = db.Column(db.Integer, nullable=False, default=5)
    is_paused = db.Column(db.Boolean, nullable=False, default=False)
    retry_policy_id = db.Column(UUID(as_uuid=False), db.ForeignKey("retry_policies.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    project = db.relationship("Project", back_populates="queues")
    retry_policy = db.relationship("RetryPolicy", back_populates="queues")
    jobs = db.relationship("Job", back_populates="queue", cascade="all, delete-orphan")
    scheduled_jobs = db.relationship("ScheduledJob", back_populates="queue", cascade="all, delete-orphan")


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

class Job(db.Model):
    __tablename__ = "jobs"
    __table_args__ = (
        # The single most important index in the whole schema: it's what lets
        # the worker's claim query find "next runnable job in this queue" in
        # O(log n) instead of scanning the table.
        Index("ix_jobs_queue_status_priority_runat", "queue_id", "status", "priority", "run_at"),
        Index("ix_jobs_batch_id", "batch_id"),
        Index("ix_jobs_idempotency_key", "idempotency_key"),
    )

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    queue_id = db.Column(UUID(as_uuid=False), db.ForeignKey("queues.id", ondelete="CASCADE"), nullable=False)

    type = db.Column(db.Enum(JobType), nullable=False, default=JobType.IMMEDIATE)
    status = db.Column(db.Enum(JobStatus), nullable=False, default=JobStatus.QUEUED, index=True)

    payload = db.Column(JSONB, nullable=False, default=dict)
    priority = db.Column(db.Integer, nullable=False, default=0)

    # For delayed / scheduled jobs: the earliest time this job may run.
    run_at = db.Column(db.DateTime(timezone=True), nullable=True, index=True)

    # For recurring jobs, points back at the definition that spawned this run.
    scheduled_job_id = db.Column(UUID(as_uuid=False), db.ForeignKey("scheduled_jobs.id", ondelete="SET NULL"), nullable=True)

    # For batch jobs: groups sibling jobs together.
    batch_id = db.Column(UUID(as_uuid=False), nullable=True)

    idempotency_key = db.Column(db.String(255), nullable=True)

    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    max_retries = db.Column(db.Integer, nullable=True)  # overrides queue's retry policy if set

    claimed_by = db.Column(UUID(as_uuid=False), db.ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)
    claimed_at = db.Column(db.DateTime(timezone=True), nullable=True)

    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)

    queue = db.relationship("Queue", back_populates="jobs")
    worker = db.relationship("Worker", back_populates="claimed_jobs")
    executions = db.relationship("JobExecution", back_populates="job", cascade="all, delete-orphan",
                                  order_by="JobExecution.attempt_number")
    logs = db.relationship("JobLog", back_populates="job", cascade="all, delete-orphan")
    dead_letter_entry = db.relationship("DeadLetterEntry", back_populates="job", uselist=False,
                                         cascade="all, delete-orphan")

    def to_dict(self, include_executions=False):
        d = {
            "id": self.id,
            "queue_id": self.queue_id,
            "type": self.type.value if self.type else None,
            "status": self.status.value if self.status else None,
            "payload": self.payload,
            "priority": self.priority,
            "run_at": self.run_at.isoformat() if self.run_at else None,
            "batch_id": self.batch_id,
            "idempotency_key": self.idempotency_key,
            "attempt_count": self.attempt_count,
            "max_retries": self.max_retries,
            "claimed_by": self.claimed_by,
            "claimed_at": self.claimed_at.isoformat() if self.claimed_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }
        if include_executions:
            d["executions"] = [e.to_dict() for e in self.executions]
        return d


class JobExecution(db.Model):
    """One row per attempt at running a job -- the audit trail."""
    __tablename__ = "job_executions"
    __table_args__ = (
        UniqueConstraint("job_id", "attempt_number", name="uq_job_attempt"),
        Index("ix_job_executions_worker", "worker_id"),
    )

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    job_id = db.Column(UUID(as_uuid=False), db.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    worker_id = db.Column(UUID(as_uuid=False), db.ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)
    attempt_number = db.Column(db.Integer, nullable=False)
    status = db.Column(db.Enum(JobStatus), nullable=False)
    started_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at = db.Column(db.DateTime(timezone=True), nullable=True)
    duration_ms = db.Column(db.Integer, nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    result = db.Column(JSONB, nullable=True)

    job = db.relationship("Job", back_populates="executions")
    worker = db.relationship("Worker", back_populates="executions")

    def to_dict(self):
        return {
            "id": self.id,
            "job_id": self.job_id,
            "worker_id": self.worker_id,
            "attempt_number": self.attempt_number,
            "status": self.status.value if self.status else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "duration_ms": self.duration_ms,
            "error_message": self.error_message,
            "result": self.result,
        }


class JobLog(db.Model):
    __tablename__ = "job_logs"
    __table_args__ = (Index("ix_job_logs_job_timestamp", "job_id", "timestamp"),)

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    job_id = db.Column(UUID(as_uuid=False), db.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    execution_id = db.Column(UUID(as_uuid=False), db.ForeignKey("job_executions.id", ondelete="CASCADE"), nullable=True)
    level = db.Column(db.Enum(LogLevel), nullable=False, default=LogLevel.INFO)
    message = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    job = db.relationship("Job", back_populates="logs")

    def to_dict(self):
        return {
            "id": self.id,
            "job_id": self.job_id,
            "execution_id": self.execution_id,
            "level": self.level.value if self.level else None,
            "message": self.message,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
        }


class ScheduledJob(db.Model):
    """Definition for a recurring (cron) job. The scheduler process reads
    these and materializes concrete `Job` rows when `next_run_at` passes."""
    __tablename__ = "scheduled_jobs"
    __table_args__ = (Index("ix_scheduled_jobs_next_run", "is_active", "next_run_at"),)

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    queue_id = db.Column(UUID(as_uuid=False), db.ForeignKey("queues.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    cron_expression = db.Column(db.String(120), nullable=False)
    payload_template = db.Column(JSONB, nullable=False, default=dict)
    priority = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    next_run_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    last_run_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    queue = db.relationship("Queue", back_populates="scheduled_jobs")

    def to_dict(self):
        return {
            "id": self.id,
            "queue_id": self.queue_id,
            "name": self.name,
            "cron_expression": self.cron_expression,
            "payload_template": self.payload_template,
            "priority": self.priority,
            "is_active": self.is_active,
            "next_run_at": self.next_run_at.isoformat() if self.next_run_at else None,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
        }


class DeadLetterEntry(db.Model):
    __tablename__ = "dead_letter_queue"

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    job_id = db.Column(UUID(as_uuid=False), db.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, unique=True)
    queue_id = db.Column(UUID(as_uuid=False), db.ForeignKey("queues.id", ondelete="CASCADE"), nullable=False)
    payload = db.Column(JSONB, nullable=False)
    error_message = db.Column(db.Text, nullable=True)
    attempt_count = db.Column(db.Integer, nullable=False)
    failed_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    job = db.relationship("Job", back_populates="dead_letter_entry")

    def to_dict(self):
        return {
            "id": self.id,
            "job_id": self.job_id,
            "queue_id": self.queue_id,
            "payload": self.payload,
            "error_message": self.error_message,
            "attempt_count": self.attempt_count,
            "failed_at": self.failed_at.isoformat() if self.failed_at else None,
        }


# ---------------------------------------------------------------------------
# Workers
# ---------------------------------------------------------------------------

class Worker(db.Model):
    __tablename__ = "workers"
    __table_args__ = (Index("ix_workers_status", "status"),)

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    hostname = db.Column(db.String(255), nullable=False)
    pid = db.Column(db.Integer, nullable=True)
    status = db.Column(db.Enum(WorkerStatus), nullable=False, default=WorkerStatus.ACTIVE)
    concurrency = db.Column(db.Integer, nullable=False, default=1)
    active_job_count = db.Column(db.Integer, nullable=False, default=0)
    capabilities = db.Column(JSONB, nullable=True)  # e.g. which queues it can serve
    started_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    last_heartbeat_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    claimed_jobs = db.relationship("Job", back_populates="worker")
    executions = db.relationship("JobExecution", back_populates="worker")
    heartbeats = db.relationship("WorkerHeartbeat", back_populates="worker", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id,
            "hostname": self.hostname,
            "pid": self.pid,
            "status": self.status.value if self.status else None,
            "concurrency": self.concurrency,
            "active_job_count": self.active_job_count,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "last_heartbeat_at": self.last_heartbeat_at.isoformat() if self.last_heartbeat_at else None,
        }


class WorkerHeartbeat(db.Model):
    __tablename__ = "worker_heartbeats"
    __table_args__ = (Index("ix_heartbeats_worker_timestamp", "worker_id", "timestamp"),)

    id = db.Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    worker_id = db.Column(UUID(as_uuid=False), db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False)
    timestamp = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    active_job_count = db.Column(db.Integer, nullable=False, default=0)

    worker = db.relationship("Worker", back_populates="heartbeats")
