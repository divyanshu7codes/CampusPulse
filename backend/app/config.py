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

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


settings = Settings()
