from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "sqlite:///./lostfound.db"
    jwt_secret: str = "dev-only-change-this-secret-before-deploying"
    jwt_expiry_minutes: int = 1440
    upload_dir: str = "uploads"
    cors_origins: str = "http://localhost:5173"
    ai_provider: Literal["offline", "mock", "clip"] = "offline"
    clip_model: str = "openai/clip-vit-base-patch32"
    admin_email: str = ""
    campus_lat: float = 28.6139
    campus_lng: float = 77.2090

    # Email delivery: "console" prints messages to stdout (local development only),
    # "memory" keeps them in-process (tests), "smtp" sends through SMTP_* (deployment).
    email_backend: Literal["memory", "console", "smtp"] = "console"
    email_from: str = "CampusPulse <no-reply@localhost>"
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

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


settings = Settings()
