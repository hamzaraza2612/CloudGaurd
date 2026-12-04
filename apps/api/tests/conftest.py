import gzip
import hashlib
import os
import tempfile
import uuid

os.environ.setdefault("CG_ENV", "test")
os.environ.setdefault("CG_DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/cloudguard_test")
os.environ["CG_REDIS_URL"] = ""
os.environ.setdefault("CG_ALLOW_PRIVATE_TARGETS", "true")  # tests run local HTTP servers
os.environ["CG_STORAGE_LOCAL_DIR"] = tempfile.mkdtemp(prefix="cg-logs-")

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from cloudguard import emailer, ratelimit
from cloudguard.config import get_settings
from cloudguard.db import reset_engine, session_factory
from cloudguard.main import app

HERE = os.path.dirname(os.path.dirname(__file__))


@pytest.fixture(scope="session", autouse=True)
def database():
    url = get_settings().database_url
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    eng.dispose()
    cfg = Config(os.path.join(HERE, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(HERE, "migrations"))
    command.upgrade(cfg, "head")
    reset_engine()
    yield


@pytest.fixture(autouse=True)
def _reset():
    ratelimit.reset()
    emailer.OUTBOX.clear()
    yield


@pytest.fixture
def db():
    s = session_factory()()
    yield s
    s.close()


class Client(TestClient):
    csrf: str = ""

    def request(self, method, url, **kw):
        headers = kw.pop("headers", None) or {}
        if self.csrf and method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            headers.setdefault("x-csrf-token", self.csrf)
        return super().request(method, url, headers=headers, **kw)


def new_client() -> Client:
    return Client(app)


def signup(org="Acme", email=None, password="correct horse battery", c=None) -> Client:
    c = c or new_client()
    email = email or f"u{uuid.uuid4().hex[:8]}@example.com"
    r = c.post("/api/v1/auth/register", json={"email": email, "password": password, "name": "Test", "organization_name": org})
    assert r.status_code == 201, r.text
    c.csrf = r.json()["csrf_token"]
    c.email = email
    c.org_id = r.json()["active_organization"]["id"]
    return c


@pytest.fixture
def owner():
    return signup()


def enroll(c: Client, name="web-1") -> tuple[str, str]:
    r = c.post("/api/v1/servers/enrollment-tokens", json={"server_name": name})
    assert r.status_code == 201, r.text
    tok = r.json()["token"]
    a = new_client()
    r = a.post("/api/v1/agent/enroll", json={"token": tok, "hostname": "host-" + name, "agent_version": "0.1.0", "os_name": "Ubuntu", "arch": "x86_64"})
    assert r.status_code == 201, r.text
    return r.json()["server_id"], r.json()["credential"]


def agent_headers(cred: str) -> dict:
    return {"authorization": f"Bearer {cred}"}


def make_chunk(lines: list[str]) -> tuple[bytes, dict]:
    raw = ("\n".join(lines) + "\n").encode()
    gz = gzip.compress(raw)
    return gz, {"compressed_size": len(gz), "uncompressed_size": len(raw), "line_count": len(lines), "sha256": hashlib.sha256(gz).hexdigest()}


def snapshot(cred, containers):
    a = new_client()
    r = a.post("/api/v1/agent/containers/snapshot", headers=agent_headers(cred), json={"docker_available": True, "docker_version": "27.0", "containers": containers})
    assert r.status_code == 200, r.text


def upload(cred, docker_id, date, lines, chunk_id=None):
    a = new_client()
    gz, meta = make_chunk(lines)
    body = {"docker_id": docker_id, "date": str(date), "chunk_id": chunk_id or uuid.uuid4().hex, **meta}
    r = a.post("/api/v1/agent/logs/upload-session", headers=agent_headers(cred), json=body)
    if r.status_code != 201 or r.json()["status"] != "ready":
        return r
    up = r.json()
    r = a.put(up["upload_path"], headers={**agent_headers(cred), "content-type": "application/gzip"}, content=gz)
    assert r.status_code == 200, r.text
    return a.post("/api/v1/agent/logs/complete-upload", headers=agent_headers(cred), json={"upload_id": up["upload_id"]})
