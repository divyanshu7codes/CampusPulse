"""Photo storage behind one small interface.

Backends (chosen by STORAGE_BACKEND):
- local: files in UPLOAD_DIR (local development and Compose).
- s3:    a private S3-compatible bucket such as Cloudflare R2. Nothing is written to the
         API's own disk, so photos survive redeploys.

Objects are named by the API only (32 hex characters plus .jpg or .png) and every method
refuses any other name. Items keep storing ``/uploads/<name>`` in image_path whichever
backend holds the bytes, so existing rows stay valid and moving a photo between backends
is a copy under the same name.

Links: ``url()`` returns a short-lived signed link (an HMAC-signed /uploads link for local,
a presigned GET for s3) unless S3_PUBLIC_BASE_URL deliberately makes the bucket public.
Nothing here logs object names, links or credentials.
"""
from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
import re
import time
from typing import Protocol

from app.config import settings

UPLOAD_PREFIX = "/uploads/"
_KEY_RE = re.compile(r"^[0-9a-f]{32}\.(?:jpg|png)$")
_MISSING_CODES = {"NoSuchKey", "NotFound", "404"}


class StorageError(Exception):
    """The storage backend could not complete the operation."""


class ObjectNotFound(StorageError):
    """No object is stored under that name."""


def valid_key(key: str | None) -> bool:
    return bool(key) and _KEY_RE.match(key) is not None


def _check(key: str) -> str:
    if not valid_key(key):
        raise ValueError("invalid storage key")
    return key


def image_path_for(key: str) -> str:
    """The value stored in items.image_path for an object."""
    return UPLOAD_PREFIX + _check(key)


def key_from_image_path(image_path: str | None) -> str | None:
    """Object name for a stored image_path. Only names the API itself generates are accepted."""
    if not image_path or not image_path.startswith(UPLOAD_PREFIX):
        return None
    key = image_path[len(UPLOAD_PREFIX):]
    return key if valid_key(key) else None


def _link_signature(key: str, expires: int) -> str:
    # Keyed with JWT_SECRET under its own label; the message can never be a JWT signing input.
    return hmac.new(settings.jwt_secret.encode("utf-8"), f"upload-link:{key}:{expires}".encode("utf-8"),
                    hashlib.sha256).hexdigest()


def verify_link(key: str, expires: int, signature: str) -> bool:
    """Whether a signed local /uploads link is genuine and has not expired."""
    if not valid_key(key) or expires <= time.time():
        return False
    return hmac.compare_digest(_link_signature(key, expires), signature)


class Storage(Protocol):
    name: str
    signed_links: bool

    def put(self, key: str, content: bytes, content_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def url(self, key: str, expires_in: int | None = None) -> str: ...


class LocalStorage:
    name = "local"
    signed_links = True

    def __init__(self, directory: str | None = None):
        self._directory = directory

    @property
    def directory(self) -> Path:
        path = Path(self._directory or settings.upload_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def put(self, key: str, content: bytes, content_type: str) -> None:
        try:
            (self.directory / _check(key)).write_bytes(content)
        except OSError as exc:
            raise StorageError(type(exc).__name__) from exc

    def get(self, key: str) -> bytes:
        try:
            return (self.directory / _check(key)).read_bytes()
        except OSError as exc:
            raise ObjectNotFound(key) from exc

    def delete(self, key: str) -> None:
        try:
            (self.directory / _check(key)).unlink(missing_ok=True)
        except OSError as exc:
            raise StorageError(type(exc).__name__) from exc

    def url(self, key: str, expires_in: int | None = None) -> str:
        """Signed link relative to the API origin; GET /uploads/<name> checks it."""
        expires = int(time.time()) + (expires_in or settings.storage_signed_url_seconds)
        return f"{UPLOAD_PREFIX}{_check(key)}?expires={expires}&signature={_link_signature(key, expires)}"


class S3Storage:
    name = "s3"

    def __init__(self, *, bucket: str, access_key_id: str, secret_access_key: str, endpoint_url: str = "",
                 region: str = "auto", public_base_url: str = "", signed_url_seconds: int = 300, client=None):
        if not bucket:
            raise ValueError("S3_BUCKET is required when STORAGE_BACKEND=s3")
        if client is None and not (access_key_id and secret_access_key):
            raise ValueError("S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY are required when STORAGE_BACKEND=s3")
        self.bucket, self.endpoint_url, self.region = bucket, endpoint_url, region or "auto"
        self.public_base_url = public_base_url.rstrip("/")
        self.signed_links = not self.public_base_url
        self.signed_url_seconds = signed_url_seconds
        self._client = client or self._build_client(access_key_id, secret_access_key)

    def __repr__(self) -> str:  # never show credentials in logs or debuggers
        return f"S3Storage(bucket={self.bucket!r}, endpoint_url={self.endpoint_url!r}, region={self.region!r})"

    def _build_client(self, access_key_id: str, secret_access_key: str):
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise RuntimeError("STORAGE_BACKEND=s3 requires boto3: pip install -r requirements.txt") from exc
        # SigV4 and path-style addressing are what R2 and other S3-compatible endpoints expect.
        return boto3.client("s3", endpoint_url=self.endpoint_url or None, region_name=self.region,
                            aws_access_key_id=access_key_id, aws_secret_access_key=secret_access_key,
                            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                          retries={"max_attempts": 3, "mode": "standard"},
                                          connect_timeout=5, read_timeout=20))

    @staticmethod
    def _error(exc: Exception, key: str) -> StorageError:
        code = str((getattr(exc, "response", None) or {}).get("Error", {}).get("Code", ""))
        return ObjectNotFound(key) if code in _MISSING_CODES else StorageError(code or type(exc).__name__)

    def put(self, key: str, content: bytes, content_type: str) -> None:
        _check(key)
        try:
            # Names are never reused, so a browser may keep its own copy; shared caches may not.
            self._client.put_object(Bucket=self.bucket, Key=key, Body=content, ContentType=content_type,
                                    CacheControl="private, max-age=3600")
        except Exception as exc:
            raise self._error(exc, key) from exc

    def get(self, key: str) -> bytes:
        _check(key)
        try:
            return self._client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:
            raise self._error(exc, key) from exc

    def delete(self, key: str) -> None:
        _check(key)
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            raise self._error(exc, key) from exc

    def url(self, key: str, expires_in: int | None = None) -> str:
        _check(key)
        if self.public_base_url:
            return f"{self.public_base_url}/{key}"
        try:
            return self._client.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": key},
                                                       ExpiresIn=expires_in or self.signed_url_seconds)
        except Exception as exc:
            raise self._error(exc, key) from exc


def build_storage() -> Storage:
    if settings.storage_backend == "s3":
        return S3Storage(bucket=settings.s3_bucket, access_key_id=settings.s3_access_key_id,
                         secret_access_key=settings.s3_secret_access_key, endpoint_url=settings.s3_endpoint_url,
                         region=settings.s3_region, public_base_url=settings.s3_public_base_url,
                         signed_url_seconds=settings.storage_signed_url_seconds)
    return LocalStorage()


_storage: Storage | None = None


def get_storage() -> Storage:
    global _storage
    if _storage is None:
        _storage = build_storage()
    return _storage


def set_storage(storage: Storage | None) -> Storage | None:
    """Replace the active backend (tests). Returns the previous one; None rebuilds from settings on next use."""
    global _storage
    previous, _storage = _storage, storage
    return previous
