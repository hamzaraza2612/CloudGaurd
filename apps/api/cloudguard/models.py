"""SQLAlchemy models. All timestamps are timezone-aware UTC."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, utcnow

ROLES = ("owner", "admin", "operator", "viewer")


def uid() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def ts(nullable: bool = True, **kw) -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=nullable, **kw)


def created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


def org_fk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = uid()
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    email_verified_at: Mapped[datetime | None] = ts()
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    phone: Mapped[str | None] = mapped_column(String(32))  # on-call SMS, international format
    # two-factor authentication (TOTP). The secret is Fernet-encrypted; enabled once the first code is confirmed.
    totp_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    totp_enabled_at: Mapped[datetime | None] = ts()
    totp_last_counter: Mapped[int | None] = mapped_column(BigInteger)  # blocks replay of a code already used
    recovery_codes: Mapped[list | None] = mapped_column(JSONB)  # sha256 hashes of unused one-time codes
    created_at: Mapped[datetime] = created()


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[uuid.UUID] = uid()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    log_collection_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    require_2fa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # OpenID Connect single sign-on: {issuer, client_id, client_secret, allowed_domains, default_role, auto_provision}
    sso_config_encrypted: Mapped[str | None] = mapped_column(Text)
    sso_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sso_enforced: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # password sign-in only for owners
    created_at: Mapped[datetime] = created()


class OrganizationMember(Base):
    __tablename__ = "organization_members"
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = created()
    user: Mapped[User] = relationship(lazy="joined")


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    expires_at: Mapped[datetime] = ts(False)
    accepted_at: Mapped[datetime | None] = ts()
    revoked_at: Mapped[datetime | None] = ts()
    created_at: Mapped[datetime] = created()


class UserSession(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = uid()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    active_organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created()
    expires_at: Mapped[datetime] = ts(False)
    last_seen_at: Mapped[datetime] = ts(False, default=utcnow)
    revoked_at: Mapped[datetime | None] = ts()
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    auth_method: Mapped[str] = mapped_column(String(16), nullable=False, default="password")  # password|mfa|sso


class _UserToken:
    id: Mapped[uuid.UUID] = uid()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = ts(False)
    used_at: Mapped[datetime | None] = ts()
    created_at: Mapped[datetime] = created()


class EmailVerificationToken(_UserToken, Base):
    __tablename__ = "email_verification_tokens"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)


class PasswordResetToken(_UserToken, Base):
    __tablename__ = "password_reset_tokens"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)


class Server(Base):
    __tablename__ = "servers"
    __table_args__ = (Index("ix_servers_org_status", "organization_id", "status"),)
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    hostname: Mapped[str | None] = mapped_column(String(255))
    os_name: Mapped[str | None] = mapped_column(String(120))
    os_version: Mapped[str | None] = mapped_column(String(120))
    kernel: Mapped[str | None] = mapped_column(String(120))
    arch: Mapped[str | None] = mapped_column(String(32))
    agent_version: Mapped[str | None] = mapped_column(String(32))
    agent_cpu_percent: Mapped[float | None] = mapped_column(Float)  # the agent's own CPU use, % of one core
    agent_rss_bytes: Mapped[int | None] = mapped_column(BigInteger)  # the agent's own memory
    ip_addresses: Mapped[list | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")  # active|disabled|revoked|deleted
    last_seen_at: Mapped[datetime | None] = ts()
    last_metrics_at: Mapped[datetime | None] = ts()
    docker_available: Mapped[bool | None] = mapped_column(Boolean)
    docker_version: Mapped[str | None] = mapped_column(String(64))
    docker_error: Mapped[str | None] = mapped_column(String(500))
    log_collection_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    collect_interval: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    agent_info: Mapped[dict | None] = mapped_column(JSONB)
    platform: Mapped[str] = mapped_column(String(16), nullable=False, default="linux", server_default="linux")  # linux|windows|kubernetes
    created_at: Mapped[datetime] = created()
    deleted_at: Mapped[datetime | None] = ts()


class AgentCredential(Base):
    __tablename__ = "agent_credentials"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False, index=True)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = created()
    last_used_at: Mapped[datetime | None] = ts()
    revoked_at: Mapped[datetime | None] = ts()


class EnrollmentToken(Base):
    __tablename__ = "enrollment_tokens"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    server_name: Mapped[str | None] = mapped_column(String(120))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    expires_at: Mapped[datetime] = ts(False)
    used_at: Mapped[datetime | None] = ts()
    server_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created()


class ServerHeartbeat(Base):
    __tablename__ = "server_heartbeats"
    __table_args__ = (Index("ix_heartbeats_server_ts", "server_id", "ts"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = ts(False)
    agent_version: Mapped[str | None] = mapped_column(String(32))
    queue_size: Mapped[int | None] = mapped_column(Integer)


class ServerMetric(Base):
    __tablename__ = "server_metrics"
    __table_args__ = (UniqueConstraint("server_id", "ts"), Index("ix_metrics_org_ts", "organization_id", "ts"))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = ts(False)
    cpu_percent: Mapped[float | None] = mapped_column(Float)
    mem_total: Mapped[int | None] = mapped_column(BigInteger)
    mem_used: Mapped[int | None] = mapped_column(BigInteger)
    mem_available: Mapped[int | None] = mapped_column(BigInteger)
    mem_percent: Mapped[float | None] = mapped_column(Float)
    swap_percent: Mapped[float | None] = mapped_column(Float)
    load1: Mapped[float | None] = mapped_column(Float)
    load5: Mapped[float | None] = mapped_column(Float)
    load15: Mapped[float | None] = mapped_column(Float)
    uptime_seconds: Mapped[int | None] = mapped_column(BigInteger)
    disk_percent_max: Mapped[float | None] = mapped_column(Float)
    disks: Mapped[list | None] = mapped_column(JSONB)
    net_rx_bytes: Mapped[int | None] = mapped_column(BigInteger)
    net_tx_bytes: Mapped[int | None] = mapped_column(BigInteger)
    net_rx_rate: Mapped[float | None] = mapped_column(Float)
    net_tx_rate: Mapped[float | None] = mapped_column(Float)
    interfaces: Mapped[list | None] = mapped_column(JSONB)
    # agent 0.3+
    cpu_breakdown: Mapped[dict | None] = mapped_column(JSONB)  # user/system/iowait/steal/... percent
    cores: Mapped[list | None] = mapped_column(JSONB)  # busy percent per core
    swap_total: Mapped[int | None] = mapped_column(BigInteger)
    swap_used: Mapped[int | None] = mapped_column(BigInteger)
    mem_cached: Mapped[int | None] = mapped_column(BigInteger)
    mem_buffers: Mapped[int | None] = mapped_column(BigInteger)
    disk_io: Mapped[list | None] = mapped_column(JSONB)  # per disk read/write bytes/s, iops, util
    tcp: Mapped[dict | None] = mapped_column(JSONB)  # connection counts by state
    procs_total: Mapped[int | None] = mapped_column(Integer)


class ProcessSnapshot(Base):
    """Busiest processes on a host (command lines redacted by the agent)."""

    __tablename__ = "process_snapshots"
    __table_args__ = (Index("ix_process_snapshots_server_ts", "server_id", "ts"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = ts(False)
    total: Mapped[int | None] = mapped_column(Integer)
    processes: Mapped[list] = mapped_column(JSONB, nullable=False)


class ContainerStat(Base):
    __tablename__ = "container_stats"
    __table_args__ = (Index("ix_container_stats_container_ts", "container_id", "ts"), Index("ix_container_stats_server_ts", "server_id", "ts"))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False)
    container_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("containers.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = ts(False)
    cpu_percent: Mapped[float | None] = mapped_column(Float)
    mem_used: Mapped[int | None] = mapped_column(BigInteger)
    mem_limit: Mapped[int | None] = mapped_column(BigInteger)
    net_rx_rate: Mapped[float | None] = mapped_column(Float)
    net_tx_rate: Mapped[float | None] = mapped_column(Float)
    blk_read_rate: Mapped[float | None] = mapped_column(Float)
    blk_write_rate: Mapped[float | None] = mapped_column(Float)
    pids: Mapped[int | None] = mapped_column(Integer)


class Container(Base):
    __tablename__ = "containers"
    __table_args__ = (UniqueConstraint("server_id", "docker_id"), Index("ix_containers_org_server", "organization_id", "server_id"))
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False)
    docker_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    image: Mapped[str | None] = mapped_column(String(500))
    state: Mapped[str] = mapped_column(String(32), nullable=False)  # running|exited|restarting|paused|created|dead|removed
    status: Mapped[str | None] = mapped_column(String(255))
    docker_created_at: Mapped[datetime | None] = ts()
    started_at: Mapped[datetime | None] = ts()
    finished_at: Mapped[datetime | None] = ts()
    restart_count: Mapped[int | None] = mapped_column(Integer)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    log_driver: Mapped[str | None] = mapped_column(String(64))
    log_supported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    labels: Mapped[dict | None] = mapped_column(JSONB)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="docker", server_default="docker")  # docker|pod|logsource
    namespace: Mapped[str | None] = mapped_column(String(120))  # kubernetes namespace
    first_seen_at: Mapped[datetime] = created()
    last_seen_at: Mapped[datetime] = ts(False, default=utcnow)
    removed_at: Mapped[datetime | None] = ts()


class ContainerDailyLogFile(Base):
    __tablename__ = "container_daily_log_files"
    __table_args__ = (UniqueConstraint("container_id", "log_date"), Index("ix_logfiles_org_date", "organization_id", "log_date"), Index("ix_logfiles_expires", "expires_at"))
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False)
    container_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("containers.id", ondelete="CASCADE"), nullable=False)
    log_date: Mapped[date] = mapped_column(Date, nullable=False)
    object_key: Mapped[str] = mapped_column(String(500), nullable=False)  # logical key of the day file (chunks live under it)
    compressed_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    uncompressed_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    line_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_ts: Mapped[datetime | None] = ts()
    last_ts: Mapped[datetime | None] = ts()
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    checksum: Mapped[str | None] = mapped_column(String(64))  # rolling sha256 over chunk checksums
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")  # active|deleting|delete_failed
    delete_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_delete_error: Mapped[str | None] = mapped_column(String(500))
    expires_at: Mapped[datetime] = ts(False)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = ts(False, default=utcnow)


class LogChunk(Base):
    __tablename__ = "log_chunks"
    __table_args__ = (UniqueConstraint("daily_file_id", "seq"), UniqueConstraint("daily_file_id", "client_chunk_id"))
    id: Mapped[uuid.UUID] = uid()
    daily_file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("container_daily_log_files.id", ondelete="CASCADE"), nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    client_chunk_id: Mapped[str] = mapped_column(String(64), nullable=False)
    object_key: Mapped[str] = mapped_column(String(500), nullable=False)
    compressed_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    uncompressed_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    first_ts: Mapped[datetime | None] = ts()
    last_ts: Mapped[datetime | None] = ts()
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = created()


class LogUploadSession(Base):
    __tablename__ = "log_upload_sessions"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False, index=True)
    container_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("containers.id", ondelete="CASCADE"), nullable=False)
    log_date: Mapped[date] = mapped_column(Date, nullable=False)
    client_chunk_id: Mapped[str] = mapped_column(String(64), nullable=False)
    compressed_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    uncompressed_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    first_ts: Mapped[datetime | None] = ts()
    last_ts: Mapped[datetime | None] = ts()
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    staged_key: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")  # pending|uploaded|completed|failed
    expires_at: Mapped[datetime] = ts(False)
    created_at: Mapped[datetime] = created()


class AlertRule(Base):
    __tablename__ = "alert_rules"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # server_offline|cpu_percent|mem_percent|disk_percent|container_unhealthy|monitor_down|ssl_expiry|service_down|apm_error_rate|apm_p95_ms
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    service: Mapped[str | None] = mapped_column(String(120))  # APM rules: limit to one service
    threshold: Mapped[float | None] = mapped_column(Float)
    params: Mapped[dict | None] = mapped_column(JSONB)  # anomaly: {"base_metric", "sensitivity"}; slo: {"slo_id"}
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="warning")  # info|warning|critical
    server_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notify_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    escalation_policy_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("escalation_policies.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created()


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        Index("uq_alerts_open_dedupe", "dedupe_key", unique=True, postgresql_where=text("state <> 'resolved'")),
        Index("ix_alerts_org_state", "organization_id", "state"),
    )
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    rule_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("alert_rules.id", ondelete="SET NULL"))
    server_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"))
    container_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("containers.id", ondelete="CASCADE"))
    monitor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("monitors.id", ondelete="CASCADE"))
    service: Mapped[str | None] = mapped_column(String(120))
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="triggered")  # triggered|acknowledged|resolved
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    value: Mapped[float | None] = mapped_column(Float)
    threshold: Mapped[float | None] = mapped_column(Float)
    triggered_at: Mapped[datetime] = created()
    acknowledged_at: Mapped[datetime | None] = ts()
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    resolved_at: Mapped[datetime | None] = ts()
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    resolve_reason: Mapped[str | None] = mapped_column(String(32))  # auto|manual
    last_value_at: Mapped[datetime | None] = ts()
    snoozed_until: Mapped[datetime | None] = ts()  # escalation pauses until then
    suppressed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # raised during a maintenance window
    escalation_policy_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("escalation_policies.id", ondelete="SET NULL"))
    escalation_step: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # next step to run
    escalation_round: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_escalation_at: Mapped[datetime | None] = ts(index=True)


class AlertEvent(Base):
    __tablename__ = "alert_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = org_fk()
    alert_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False, index=True)
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    data: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_unread", "user_id", "read_at"),)
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    alert_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("alerts.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    read_at: Mapped[datetime | None] = ts()
    created_at: Mapped[datetime] = created()


class Plan(Base):
    __tablename__ = "plans"
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    price_cents: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    interval: Mapped[str] = mapped_column(String(16), nullable=False, default="month")
    max_servers: Mapped[int | None] = mapped_column(Integer)  # None = unlimited
    max_members: Mapped[int | None] = mapped_column(Integer)
    log_quota_mb_per_day: Mapped[int | None] = mapped_column(Integer)
    features: Mapped[dict | None] = mapped_column(JSONB)
    provider_price_id: Mapped[str | None] = mapped_column(String(128))
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_trial: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Subscription(Base):
    __tablename__ = "subscriptions"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True)
    plan_code: Mapped[str] = mapped_column(String(32), ForeignKey("plans.code"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # trialing|active|past_due|canceled|expired
    trial_ends_at: Mapped[datetime | None] = ts()
    current_period_end: Mapped[datetime | None] = ts()
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provider: Mapped[str | None] = mapped_column(String(32))
    provider_customer_id: Mapped[str | None] = mapped_column(String(128))
    provider_subscription_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    updated_at: Mapped[datetime] = ts(False, default=utcnow)
    plan: Mapped[Plan] = relationship(lazy="joined")


class BillingEvent(Base):
    __tablename__ = "billing_events"
    __table_args__ = (UniqueConstraint("provider", "event_id"),)
    id: Mapped[uuid.UUID] = uid()
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    type: Mapped[str] = mapped_column(String(128), nullable=False)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="SET NULL"))
    payload: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="received")  # received|processed|failed|ignored
    error: Mapped[str | None] = mapped_column(String(500))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = created()
    processed_at: Mapped[datetime | None] = ts()


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("provider", "provider_invoice_id"),)
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_invoice_id: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    hosted_url: Mapped[str | None] = mapped_column(String(1000))
    issued_at: Mapped[datetime] = created()


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_org_created", "organization_id", "created_at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False, default="user")  # user|agent|system|platform_admin
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str | None] = mapped_column(String(32))
    resource_id: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(64))
    meta: Mapped[dict | None] = mapped_column("metadata", JSONB)
    created_at: Mapped[datetime] = created()


class JobRecord(Base):
    __tablename__ = "background_job_records"
    __table_args__ = (Index("ix_jobs_name_started", "name", "started_at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # running|success|failed
    started_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None] = ts()
    details: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------- Phase 1: uptime, channels, status page, services


class Monitor(Base):
    """External check run by the platform: HTTP(S) (with TLS expiry) or TCP."""

    __tablename__ = "monitors"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False, default="http")  # http|tcp|multistep
    steps: Mapped[list | None] = mapped_column(JSONB)  # multistep: [{name, method, url, headers, body, expect_status, expect_text, extract}]
    target: Mapped[str] = mapped_column(String(2000), nullable=False)  # URL, or host:port for tcp
    method: Mapped[str] = mapped_column(String(8), nullable=False, default="GET")
    expected_status: Mapped[str] = mapped_column(String(32), nullable=False, default="200-399")
    keyword: Mapped[str | None] = mapped_column(String(200))
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    failure_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    ssl_expiry_days: Mapped[int] = mapped_column(Integer, nullable=False, default=14)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)  # shown on status page
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")  # pending|up|down|paused
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_checked_at: Mapped[datetime | None] = ts()
    next_check_at: Mapped[datetime | None] = ts(index=True)
    state_changed_at: Mapped[datetime | None] = ts()
    last_response_ms: Mapped[float | None] = mapped_column(Float)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(String(500))
    ssl_expires_at: Mapped[datetime | None] = ts()
    ssl_issuer: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created()


class MonitorCheck(Base):
    __tablename__ = "monitor_checks"
    __table_args__ = (Index("ix_monitor_checks_monitor_ts", "monitor_id", "ts"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    monitor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("monitors.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = ts(False, default=utcnow)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer)
    response_ms: Mapped[float | None] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(String(500))


class NotificationChannel(Base):
    __tablename__ = "notification_channels"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # slack|telegram|webhook|whatsapp
    config_encrypted: Mapped[str] = mapped_column(Text, nullable=False)  # Fernet-encrypted JSON
    min_severity: Mapped[str] = mapped_column(String(16), nullable=False, default="warning")
    notify_resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_sent_at: Mapped[datetime | None] = ts()
    last_error: Mapped[str | None] = mapped_column(String(500))
    last_error_at: Mapped[datetime | None] = ts()
    created_at: Mapped[datetime] = created()


class StatusPage(Base):
    __tablename__ = "status_pages"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = created()


class ServiceInstance(Base):
    """A database / web server the agent checks locally (mysql|postgres|redis|nginx)."""

    __tablename__ = "service_instances"
    __table_args__ = (UniqueConstraint("server_id", "kind", "name"),)
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_error: Mapped[str | None] = mapped_column(String(500))
    last_data: Mapped[dict | None] = mapped_column(JSONB)
    last_seen_at: Mapped[datetime] = ts(False, default=utcnow)
    created_at: Mapped[datetime] = created()


class ServiceSample(Base):
    __tablename__ = "service_samples"
    __table_args__ = (Index("ix_service_samples_inst_ts", "instance_id", "ts"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    instance_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("service_instances.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = ts(False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    data: Mapped[dict | None] = mapped_column(JSONB)


# ---------------------------------------------------------------- Phase 2: container events, log index, incidents


class ContainerEvent(Base):
    __tablename__ = "container_events"
    __table_args__ = (Index("ix_container_events_server_ts", "server_id", "ts"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = org_fk()
    server_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False)
    container_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("containers.id", ondelete="CASCADE"), nullable=False, index=True)
    ts: Mapped[datetime] = ts(False, default=utcnow)
    event: Mapped[str] = mapped_column(String(32), nullable=False)  # created|started|stopped|restarted|removed|state_changed
    data: Mapped[dict | None] = mapped_column(JSONB)


class LogLine(Base):
    """Searchable copy of collected log lines (same 7-day retention as the log files)."""

    __tablename__ = "log_lines"
    __table_args__ = (
        Index("ix_log_lines_org_ts", "organization_id", "ts"),
        Index("ix_log_lines_container_ts", "container_id", "ts"),
        Index("ix_log_lines_message_trgm", "message", postgresql_using="gin", postgresql_ops={"message": "gin_trgm_ops"}),
        Index("ix_log_lines_org_trace", "organization_id", "trace_id", postgresql_where=text("trace_id IS NOT NULL")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    server_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"))
    container_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("containers.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = ts(False)
    stream: Mapped[str] = mapped_column(String(8), nullable=False)
    level: Mapped[str | None] = mapped_column(String(8))  # error|warn|info|debug
    message: Mapped[str] = mapped_column(Text, nullable=False)
    trace_id: Mapped[str | None] = mapped_column(String(32))  # for logs in context
    span_id: Mapped[str | None] = mapped_column(String(16))
    service: Mapped[str | None] = mapped_column(String(120))  # app logs sent over OTLP


class IncidentAnalysis(Base):
    __tablename__ = "incident_analyses"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    alert_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # ai
    model: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- Phase 3: APM (OpenTelemetry)


class IngestKey(Base):
    __tablename__ = "ingest_keys"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="server", server_default="server")  # server|browser
    allowed_origins: Mapped[list | None] = mapped_column(JSONB)  # browser keys: page origins allowed to send RUM
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    last_used_at: Mapped[datetime | None] = ts()
    revoked_at: Mapped[datetime | None] = ts()
    created_at: Mapped[datetime] = created()


class Span(Base):
    __tablename__ = "spans"
    __table_args__ = (
        Index("ix_spans_org_service_start", "organization_id", "service", "start_ts"),
        Index("ix_spans_org_trace", "organization_id", "trace_id"),
        Index("ix_spans_org_start", "organization_id", "start_ts"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(32), nullable=False)
    span_id: Mapped[str] = mapped_column(String(16), nullable=False)
    parent_span_id: Mapped[str | None] = mapped_column(String(16))
    service: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    kind: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # OTel SpanKind
    is_root: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # entry span of its service (no local parent)
    start_ts: Mapped[datetime] = ts(False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    error: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status_message: Mapped[str | None] = mapped_column(String(500))
    http_method: Mapped[str | None] = mapped_column(String(16))
    http_route: Mapped[str | None] = mapped_column(String(300))
    http_status: Mapped[int | None] = mapped_column(Integer)
    db_system: Mapped[str | None] = mapped_column(String(32))
    db_statement: Mapped[str | None] = mapped_column(String(2000))
    attributes: Mapped[dict | None] = mapped_column(JSONB)
    events: Mapped[list | None] = mapped_column(JSONB)
    peer: Mapped[str | None] = mapped_column(String(255))  # called service / host / database for client spans
    category: Mapped[str | None] = mapped_column(String(16))  # web|db|cache|external|messaging|internal
    service_version: Mapped[str | None] = mapped_column(String(64))
    host_name: Mapped[str | None] = mapped_column(String(255))


class ErrorGroup(Base):
    __tablename__ = "error_groups"
    __table_args__ = (UniqueConstraint("organization_id", "fingerprint"), Index("ix_error_groups_org_last", "organization_id", "last_seen_at"))
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    service: Mapped[str] = mapped_column(String(120), nullable=False)
    exc_type: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(String(1000), nullable=False)
    stacktrace: Mapped[str | None] = mapped_column(Text)
    route: Mapped[str | None] = mapped_column(String(300))
    count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    first_seen_at: Mapped[datetime] = ts(False)
    last_seen_at: Mapped[datetime] = ts(False)
    last_trace_id: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")  # open|resolved|ignored
    resolved_at: Mapped[datetime | None] = ts()


# ---------------------------------------------------------------- 0.3: APM settings, deployments, app metrics, dashboards, SLOs, RUM


class ApmService(Base):
    __tablename__ = "apm_services"
    __table_args__ = (UniqueConstraint("organization_id", "name"),)
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    apdex_t_ms: Mapped[float] = mapped_column(Float, nullable=False, default=500.0)
    language: Mapped[str | None] = mapped_column(String(32))
    sdk: Mapped[str | None] = mapped_column(String(64))
    version: Mapped[str | None] = mapped_column(String(64))
    environment: Mapped[str | None] = mapped_column(String(64))
    first_seen_at: Mapped[datetime] = created()
    last_seen_at: Mapped[datetime] = ts(False, default=utcnow)


class Deployment(Base):
    __tablename__ = "deployments"
    __table_args__ = (Index("ix_deployments_org_service_ts", "organization_id", "service", "ts"),)
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    service: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    revision: Mapped[str | None] = mapped_column(String(64))
    deployed_by: Mapped[str | None] = mapped_column(String(120))
    source: Mapped[str] = mapped_column(String(8), nullable=False, default="api")  # api|auto
    ts: Mapped[datetime] = ts(False, default=utcnow)


class AppMetricPoint(Base):
    """Application metrics received over OTLP (gauges, sums, histogram summaries)."""

    __tablename__ = "app_metric_points"
    __table_args__ = (Index("ix_app_metric_points_org_name_ts", "organization_id", "name", "ts"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    service: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # gauge|sum|histogram
    ts: Mapped[datetime] = ts(False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    attributes: Mapped[dict | None] = mapped_column(JSONB)


class Dashboard(Base):
    __tablename__ = "dashboards"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    widgets: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # [{id, title, query, viz, w, h}]
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = ts(False, default=utcnow)


class Slo(Base):
    __tablename__ = "slos"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # apm_availability|apm_latency|monitor_uptime
    service: Mapped[str | None] = mapped_column(String(120))
    monitor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("monitors.id", ondelete="CASCADE"))
    latency_ms: Mapped[float | None] = mapped_column(Float)
    target: Mapped[float] = mapped_column(Float, nullable=False)  # percent, e.g. 99.9
    window_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    created_at: Mapped[datetime] = created()


class RumEvent(Base):
    """Browser real-user monitoring: page views, Core Web Vitals and JavaScript errors."""

    __tablename__ = "rum_events"
    __table_args__ = (Index("ix_rum_events_org_app_ts", "organization_id", "app", "ts"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    app: Mapped[str] = mapped_column(String(120), nullable=False)
    ts: Mapped[datetime] = ts(False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # pageview|vital|error|resource
    page: Mapped[str] = mapped_column(String(500), nullable=False)
    name: Mapped[str | None] = mapped_column(String(64))  # LCP|INP|CLS|FCP|TTFB|load, or the error type
    value: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str | None] = mapped_column(String(1000))
    session: Mapped[str | None] = mapped_column(String(64))
    browser: Mapped[str | None] = mapped_column(String(32))
    device: Mapped[str | None] = mapped_column(String(16))  # desktop|mobile|tablet
    trace_id: Mapped[str | None] = mapped_column(String(32))


class MaintenanceWindow(Base):
    """While active, alerts in scope are still recorded but nobody is notified or paged."""

    __tablename__ = "maintenance_windows"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500))
    server_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"))  # null = everything
    monitor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("monitors.id", ondelete="CASCADE"))
    service: Mapped[str | None] = mapped_column(String(120))
    starts_at: Mapped[datetime] = ts(False)
    ends_at: Mapped[datetime] = ts(False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created()


class OnCallSchedule(Base):
    """A rotation of people. The person on call is derived from the anchor time, the rotation length and overrides."""

    __tablename__ = "oncall_schedules"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    rotation: Mapped[str] = mapped_column(String(16), nullable=False, default="weekly")  # daily|weekly
    handoff_time: Mapped[str] = mapped_column(String(5), nullable=False, default="09:00")  # local time
    handoff_weekday: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # weekly: 0 = Monday
    anchor_date: Mapped[date] = mapped_column(Date, nullable=False)  # first shift starts on/after this date
    participants: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # ordered user ids
    overrides: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # [{user_id, starts_at, ends_at}]
    created_at: Mapped[datetime] = created()


class EscalationPolicy(Base):
    """Steps run in order until someone acknowledges: [{delay_minutes, targets: [{type: user|schedule|channel, id}]}]."""

    __tablename__ = "escalation_policies"
    id: Mapped[uuid.UUID] = uid()
    organization_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    repeat: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # extra rounds after the last step
    min_severity: Mapped[str] = mapped_column(String(16), nullable=False, default="critical")
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = created()
