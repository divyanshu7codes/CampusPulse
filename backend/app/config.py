from email.utils import parseaddr
import os
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "dev-only-change-this-secret-before-deploying"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}


class ConfigurationError(RuntimeError):
    """The deployment's settings are not safe to run with. The message never contains setting values."""


def _public_https(url: str, *, origin_only: bool = False) -> bool:
    """An https:// URL on a real host; with origin_only, nothing after the host (as browsers send Origin)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return False
    if parts.scheme != "https" or not host or "*" in url or host in _LOCAL_HOSTS or host.endswith(".localhost"):
        return False
    return not origin_only or (parts.path in ("", "/") and not parts.query and not parts.fragment)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)
    # "production" turns on the startup check below (see production_problems). Unset means development,
    # except on Render, which is always treated as production.
    app_env: Literal["development", "production"] | None = None
    database_url: str = "sqlite:///./lostfound.db"
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_expiry_minutes: int = 1440
    upload_dir: str = "uploads"
    # Photo storage: "local" writes to UPLOAD_DIR (development, Compose); "s3" uses a private
    # S3-compatible bucket such as Cloudflare R2 and needs S3_BUCKET and both S3 keys.
    storage_backend: Literal["local", "s3"] = "local"
    s3_endpoint_url: str = ""  # R2: https://<account id>.r2.cloudflarestorage.com (empty = AWS S3)
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"
    # Only for a deliberately public bucket/domain: photo links become {base}/{name} and never expire.
    # Empty (default) keeps the bucket private behind short-lived signed links.
    s3_public_base_url: str = ""
    storage_signed_url_seconds: int = 300
    # True: GET /uploads/<name> also works without sign-in (older clients; the name is the only secret).
    # False: only signed links from GET /api/items/{id}/image-url work, which is all the web app uses;
    # set LEGACY_UPLOAD_LINKS=false in production.
    legacy_upload_links: bool = False
    cors_origins: str = "http://localhost:5173"
    ai_provider: Literal["offline", "mock", "clip"] = "offline"
    clip_model: str = "openai/clip-vit-base-patch32"
    admin_email: str = ""
    campus_lat: float = 28.6139
    campus_lng: float = 77.2090

    # Email delivery: "console" prints messages to stdout (local development only),
    # "memory" keeps them in-process (tests), "smtp" sends through SMTP_* (deployment).
    email_backend: Literal["memory", "console", "smtp"] = "console"
    # Sender address. EMAIL_FROM, or SMTP_FROM as an alias.
    email_from: str = Field("CampusPulse <no-reply@localhost>", validation_alias=AliasChoices("email_from", "smtp_from"))
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_timeout_seconds: float = 10.0
    # Base URL of the web app; verification links are {frontend_url}/verify-email#token=...
    frontend_url: str = "http://localhost:5173"
    verification_token_hours: int = 24
    verification_resend_seconds: int = 60
    verification_max_per_hour: int = 5
    verification_max_per_day: int = 10

    # Image intelligence: runs on the cleaned photo after upload, in a background task.
    # OCR: "tesseract" (falls back to no text if the binary is missing), "fake" (tests) or "none".
    ocr_backend: Literal["none", "fake", "tesseract"] = "tesseract"
    ocr_timeout_seconds: float = 20.0
    ocr_languages: str = "eng"
    # Optional object/material labels: "clip" needs the optional CLIP build (see README).
    attribute_backend: Literal["none", "clip"] = "none"
    # HMAC key for serial/asset-tag fingerprints. Empty = identifier-like text is discarded.
    image_identifier_hash_secret: str = ""

    @field_validator("database_url")
    @classmethod
    def _use_psycopg3(cls, value: str) -> str:
        # Managed providers hand out postgres:// or postgresql:// URLs; only the psycopg 3 driver is installed.
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix):]
        return value

    @property
    def allowed_origins(self) -> list[str]:
        # Browsers send Origin without a trailing slash, so "https://app.example/" would never match.
        return [origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip().rstrip("/")]

    @property
    def is_production(self) -> bool:
        if self.app_env is not None:
            return self.app_env == "production"
        return bool(os.environ.get("RENDER"))

    def production_problems(self) -> list[str]:
        """Everything that would make a production deployment silently run on development defaults."""
        problems = []
        if self.jwt_secret == DEFAULT_JWT_SECRET or len(self.jwt_secret) < 32:
            problems.append("JWT_SECRET must be a private random value of at least 32 characters")
        if not self.database_url.startswith("postgresql+psycopg://"):
            problems.append("DATABASE_URL must be a PostgreSQL URL (postgresql+psycopg://...); SQLite is for local development")
        origins = self.allowed_origins
        if not origins or not all(_public_https(origin, origin_only=True) for origin in origins):
            problems.append("CORS_ORIGINS must list the exact https:// origin(s) of the web app (no localhost, wildcard or path)")
        if not _public_https(self.frontend_url):
            problems.append("FRONTEND_URL must be the public https:// URL of the web app")
        elif "{0.scheme}://{0.netloc}".format(urlsplit(self.frontend_url)) not in origins:
            problems.append("CORS_ORIGINS must include the origin of FRONTEND_URL")
        if self.storage_backend != "s3":
            problems.append("STORAGE_BACKEND must be s3 (photos on the server's own disk do not survive a redeploy)")
        else:
            missing = [name for name, value in (("S3_BUCKET", self.s3_bucket), ("S3_ACCESS_KEY_ID", self.s3_access_key_id),
                                                ("S3_SECRET_ACCESS_KEY", self.s3_secret_access_key)) if not value]
            if missing:
                problems.append(", ".join(missing) + " must be set for STORAGE_BACKEND=s3")
            if self.s3_endpoint_url and not _public_https(self.s3_endpoint_url):
                problems.append("S3_ENDPOINT_URL must be an https:// URL")
        if self.email_backend != "smtp" or not self.smtp_host:
            problems.append("EMAIL_BACKEND must be smtp with SMTP_HOST set (otherwise verification emails are never delivered)")
        sender = parseaddr(self.email_from)[1]
        if "@" not in sender or sender.rsplit("@", 1)[1] in _LOCAL_HOSTS:
            problems.append("EMAIL_FROM (or SMTP_FROM) must be a real sender address")
        return problems

    def require_production_ready(self) -> None:
        """In production, refuse to start on development defaults. Does nothing in development."""
        problems = self.production_problems() if self.is_production else []
        if problems:
            raise ConfigurationError("Refusing to start: production configuration is incomplete.\n"
                                     + "\n".join(f"  - {problem}" for problem in problems)
                                     + "\nSet these in the service's environment (for local development, set APP_ENV=development).")


settings = Settings()
settings.require_production_ready()
