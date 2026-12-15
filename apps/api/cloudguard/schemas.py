import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

Role = Literal["owner", "admin", "operator", "viewer"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterIn(Strict):
    email: EmailStr
    password: str = Field(min_length=10, max_length=256)
    name: str = Field(default="", max_length=120)
    organization_name: str | None = Field(default=None, min_length=2, max_length=120)
    invitation_token: str | None = Field(default=None, max_length=200)


class LoginIn(Strict):
    email: EmailStr
    password: str = Field(max_length=256)


class EmailIn(Strict):
    email: EmailStr


class TokenIn(Strict):
    token: str = Field(min_length=10, max_length=200)


class ResetIn(Strict):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=10, max_length=256)


class ProfileIn(Strict):
    name: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    phone: str | None = Field(default=None, max_length=32, pattern=r"^(\+[0-9]{8,15})?$")  # "" clears it


class PasswordChangeIn(Strict):
    current_password: str = Field(max_length=256)
    new_password: str = Field(min_length=10, max_length=256)


class OrgCreateIn(Strict):
    name: str = Field(min_length=2, max_length=120)


class OrgPatchIn(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    log_collection_enabled: bool | None = None


class InviteIn(Strict):
    email: EmailStr
    role: Literal["admin", "operator", "viewer"]


class MemberPatchIn(Strict):
    role: Role


class EnrollTokenIn(Strict):
    server_name: str | None = Field(default=None, max_length=120)


class ServerPatchIn(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    status: Literal["active", "disabled"] | None = None
    collect_interval: int | None = Field(default=None, ge=10, le=300)


class LogCollectionIn(Strict):
    enabled: bool


# ---------- agent ----------
class AgentHost(BaseModel):
    model_config = ConfigDict(extra="ignore")
    hostname: str = Field(max_length=255)
    os_name: str | None = Field(default=None, max_length=120)
    os_version: str | None = Field(default=None, max_length=120)
    kernel: str | None = Field(default=None, max_length=120)
    arch: str | None = Field(default=None, max_length=32)
    agent_version: str = Field(max_length=32)
    platform: Literal["linux", "windows", "kubernetes"] | None = None
    ip_addresses: list[str] = Field(default_factory=list, max_length=32)

    @field_validator("ip_addresses")
    @classmethod
    def _ips(cls, v):
        return [x[:64] for x in v]


class EnrollIn(AgentHost):
    token: str = Field(min_length=10, max_length=200)


class HeartbeatIn(AgentHost):
    queue_size: int = Field(default=0, ge=0, le=10**6)
    docker_available: bool | None = None
    docker_version: str | None = Field(default=None, max_length=64)
    docker_error: str | None = Field(default=None, max_length=500)
    agent_cpu_percent: float | None = Field(default=None, ge=0, le=10000)
    agent_rss_bytes: int | None = Field(default=None, ge=0, le=1 << 40)


class DiskIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    mount: str = Field(max_length=255)
    fstype: str | None = Field(default=None, max_length=32)
    total: int = Field(ge=0)
    used: int = Field(ge=0)
    percent: float = Field(ge=0, le=100)
    device: str | None = Field(default=None, max_length=64)
    inodes_percent: float | None = Field(default=None, ge=0, le=100)


class IfaceIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(max_length=64)
    up: bool
    rx_bytes: int = Field(ge=0)
    tx_bytes: int = Field(ge=0)
    rx_rate: float | None = Field(default=None, ge=0)
    tx_rate: float | None = Field(default=None, ge=0)
    rx_errors: int | None = Field(default=None, ge=0)
    tx_errors: int | None = Field(default=None, ge=0)
    rx_drops: int | None = Field(default=None, ge=0)
    tx_drops: int | None = Field(default=None, ge=0)


class DiskIoIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(max_length=64)
    read_bps: float = Field(ge=0)
    write_bps: float = Field(ge=0)
    read_iops: float | None = Field(default=None, ge=0)
    write_iops: float | None = Field(default=None, ge=0)
    util: float | None = Field(default=None, ge=0, le=100)


class ProcessIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pid: int = Field(ge=0)
    name: str = Field(max_length=128)
    cmd: str | None = Field(default=None, max_length=300)
    user: str | None = Field(default=None, max_length=64)
    cpu: float | None = Field(default=None, ge=0)
    rss: int | None = Field(default=None, ge=0)
    state: str | None = Field(default=None, max_length=16)


class MetricIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ts: datetime
    cpu_percent: float | None = Field(default=None, ge=0, le=100)
    mem_total: int | None = Field(default=None, ge=0)
    mem_used: int | None = Field(default=None, ge=0)
    mem_available: int | None = Field(default=None, ge=0)
    mem_percent: float | None = Field(default=None, ge=0, le=100)
    swap_percent: float | None = Field(default=None, ge=0, le=100)
    load1: float | None = Field(default=None, ge=0)
    load5: float | None = Field(default=None, ge=0)
    load15: float | None = Field(default=None, ge=0)
    uptime_seconds: int | None = Field(default=None, ge=0)
    disks: list[DiskIn] = Field(default_factory=list, max_length=64)
    interfaces: list[IfaceIn] = Field(default_factory=list, max_length=64)
    net_rx_rate: float | None = Field(default=None, ge=0)
    net_tx_rate: float | None = Field(default=None, ge=0)
    cpu_breakdown: dict[str, float] | None = Field(default=None, max_length=12)
    cores: list[float | None] | None = Field(default=None, max_length=1024)
    swap_total: int | None = Field(default=None, ge=0)
    swap_used: int | None = Field(default=None, ge=0)
    mem_cached: int | None = Field(default=None, ge=0)
    mem_buffers: int | None = Field(default=None, ge=0)
    disk_io: list[DiskIoIn] = Field(default_factory=list, max_length=64)
    tcp: dict[str, int] | None = Field(default=None, max_length=16)
    procs_total: int | None = Field(default=None, ge=0)
    processes: list[ProcessIn] = Field(default_factory=list, max_length=60)


class MetricsBatchIn(Strict):
    samples: list[MetricIn] = Field(min_length=1, max_length=500)


class ServiceSampleIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    kind: Literal["mysql", "postgres", "redis", "nginx", "mongodb", "rabbitmq", "windows_service", "iis", "mssql", "k8s_node"]
    name: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.:@/ -]+$")
    ts: datetime | None = None
    ok: bool
    error: str | None = Field(default=None, max_length=500)
    data: dict[str, float | int | str | bool | None] | None = Field(default=None, max_length=60)


class ServicesIn(Strict):
    services: list[ServiceSampleIn] = Field(min_length=1, max_length=50)


class LogLineIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ts: datetime | None = None
    level: Literal["error", "warn", "info", "debug"] | None = None
    message: str = Field(min_length=1, max_length=8000)


class LogLinesIn(Strict):
    """Lines from a non-Docker source on the host (Windows Event Log, a log file)."""

    source: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.:@/ -]+$")
    lines: list[LogLineIn] = Field(min_length=1, max_length=1000)


class ContainerIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    docker_id: str = Field(pattern=r"^[a-f0-9]{12,64}$")
    kind: Literal["docker", "pod"] = "docker"
    namespace: str | None = Field(default=None, max_length=120)
    name: str = Field(max_length=255)
    image: str | None = Field(default=None, max_length=500)
    state: str = Field(max_length=32)
    status: str | None = Field(default=None, max_length=255)
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    restart_count: int | None = Field(default=None, ge=0)
    exit_code: int | None = None
    log_driver: str | None = Field(default=None, max_length=64)
    labels: dict[str, str] = Field(default_factory=dict)

    @field_validator("labels")
    @classmethod
    def _labels(cls, v):
        # safe limits: at most 50 labels, truncated keys/values
        return {str(k)[:128]: str(val)[:256] for k, val in list(v.items())[:50]}


class ContainerSnapshotIn(Strict):
    docker_available: bool
    docker_version: str | None = Field(default=None, max_length=64)
    docker_error: str | None = Field(default=None, max_length=500)
    containers: list[ContainerIn] = Field(default_factory=list, max_length=1000)
    stats: list["ContainerStatIn"] = Field(default_factory=list, max_length=1000)


class ContainerStatIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    docker_id: str = Field(pattern=r"^[a-f0-9]{12,64}$")
    ts: datetime | None = None
    cpu_percent: float | None = Field(default=None, ge=0)
    mem_used: int | None = Field(default=None, ge=0)
    mem_limit: int | None = Field(default=None, ge=0)
    net_rx_rate: float | None = Field(default=None, ge=0)
    net_tx_rate: float | None = Field(default=None, ge=0)
    blk_read_rate: float | None = Field(default=None, ge=0)
    blk_write_rate: float | None = Field(default=None, ge=0)
    pids: int | None = Field(default=None, ge=0)


class UploadSessionIn(Strict):
    docker_id: str = Field(pattern=r"^[a-f0-9]{12,64}$")
    date: date
    chunk_id: str = Field(pattern=r"^[A-Za-z0-9\-]{8,64}$")
    compressed_size: int = Field(gt=0)
    uncompressed_size: int = Field(ge=0)
    line_count: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    truncated: bool = False


class CompleteUploadIn(Strict):
    upload_id: uuid.UUID


# ---------- alerts ----------
AlertMetric = Literal["server_offline", "cpu_percent", "mem_percent", "disk_percent", "container_unhealthy", "monitor_down", "ssl_expiry", "service_down",
                      "apm_error_rate", "apm_p95_ms", "anomaly", "slo_burn"]


class AlertParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_metric: Literal["cpu_percent", "mem_percent", "apm_p95_ms", "apm_error_rate", "apm_throughput"] | None = None
    sensitivity: Literal["low", "medium", "high"] = "medium"
    slo_id: uuid.UUID | None = None
THRESHOLD_METRICS = ("cpu_percent", "mem_percent", "disk_percent", "apm_error_rate", "apm_p95_ms")
PERCENT_METRICS = ("cpu_percent", "mem_percent", "disk_percent", "apm_error_rate")


class AlertRuleIn(Strict):
    name: str = Field(min_length=1, max_length=120)
    metric: AlertMetric
    threshold: float | None = Field(default=None, ge=0, le=10_000_000)
    duration_seconds: int = Field(default=300, ge=0, le=86400)
    severity: Literal["info", "warning", "critical"] = "warning"
    server_id: uuid.UUID | None = None
    service: str | None = Field(default=None, max_length=120)
    params: AlertParams | None = None
    enabled: bool = True
    notify_email: bool = True
    escalation_policy_id: uuid.UUID | None = None


class AlertRulePatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    threshold: float | None = Field(default=None, ge=0, le=10_000_000)
    duration_seconds: int | None = Field(default=None, ge=0, le=86400)
    severity: Literal["info", "warning", "critical"] | None = None
    enabled: bool | None = None
    notify_email: bool | None = None
    params: AlertParams | None = None
    escalation_policy_id: uuid.UUID | None = None


class CheckoutIn(Strict):
    plan_code: str = Field(max_length=32)


ContainerSnapshotIn.model_rebuild()
