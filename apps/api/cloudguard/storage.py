"""Object storage abstraction for log chunks. Keys are generated server-side only."""

import os
import re
import tempfile
from pathlib import Path

from .config import get_settings

_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9/_.\-]{0,400}$")


class StorageError(Exception):
    pass


def _check(key: str) -> str:
    if not _KEY_RE.match(key) or ".." in key or key.startswith("/"):
        raise StorageError("invalid object key")
    return key


class LocalStorage:
    def __init__(self, base: str):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.base / _check(key)).resolve()
        if not str(p).startswith(str(self.base.resolve()) + os.sep):
            raise StorageError("invalid object key")
        return p

    def put(self, key: str, data: bytes) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".tmp-")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as e:
            raise StorageError("object not found") from e

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink()
        except FileNotFoundError:
            pass

    def move(self, src: str, dst: str) -> None:
        d = self._path(dst)
        d.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self._path(src), d)

    def delete_prefix(self, prefix: str) -> None:
        root = self._path(prefix.rstrip("/"))
        if root.is_dir():
            for p in sorted(root.rglob("*"), reverse=True):
                p.unlink() if p.is_file() else p.rmdir()
            root.rmdir()


class S3Storage:
    def __init__(self):
        import boto3

        s = get_settings()
        self.bucket = s.s3_bucket
        self.c = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url or None,
            region_name=s.s3_region,
            aws_access_key_id=s.s3_access_key_id or None,
            aws_secret_access_key=s.s3_secret_access_key or None,
        )

    def put(self, key: str, data: bytes) -> None:
        self.c.put_object(Bucket=self.bucket, Key=_check(key), Body=data, ContentType="application/gzip")

    def get(self, key: str) -> bytes:
        try:
            return self.c.get_object(Bucket=self.bucket, Key=_check(key))["Body"].read()
        except self.c.exceptions.NoSuchKey as e:
            raise StorageError("object not found") from e

    def delete(self, key: str) -> None:
        self.c.delete_object(Bucket=self.bucket, Key=_check(key))

    def move(self, src: str, dst: str) -> None:
        self.c.copy_object(Bucket=self.bucket, Key=_check(dst), CopySource={"Bucket": self.bucket, "Key": _check(src)})
        self.delete(src)

    def delete_prefix(self, prefix: str) -> None:
        paginator = self.c.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=_check(prefix)):
            objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objs:
                self.c.delete_objects(Bucket=self.bucket, Delete={"Objects": objs})


_storage = None


def get_storage():
    global _storage
    if _storage is None:
        s = get_settings()
        _storage = S3Storage() if s.storage_backend == "s3" else LocalStorage(s.storage_local_dir)
    return _storage


def set_storage(obj) -> None:
    global _storage
    _storage = obj
