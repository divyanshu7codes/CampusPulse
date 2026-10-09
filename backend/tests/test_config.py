"""Production startup check: a deployment must stop rather than run on development defaults.

Settings objects are built directly (no .env file), so nothing here depends on the machine's
environment. All hosts, addresses and secrets below are synthetic.
"""
import pytest

from app.config import ConfigurationError, DEFAULT_JWT_SECRET, Settings

SECRET = "test-only-jwt-secret-0123456789-abcdefghij"
PRODUCTION = {
    "app_env": "production", "jwt_secret": SECRET,
    "database_url": "postgresql+psycopg://campus:pw@db.internal.example:5432/lostfound",
    "cors_origins": "https://campuspulse.vercel.example", "frontend_url": "https://campuspulse.vercel.example",
    "storage_backend": "s3", "s3_endpoint_url": "https://account-id.r2.example", "s3_bucket": "campus-photos",
    "s3_access_key_id": "test-only-access-key-id", "s3_secret_access_key": "test-only-secret-access-key",
    "email_backend": "smtp", "smtp_host": "smtp.mail.example", "email_from": "CampusPulse <no-reply@mail.example>",
}


def make(**overrides):
    return Settings(_env_file=None, **{**PRODUCTION, **overrides})


def problems(**overrides):
    return " | ".join(make(**overrides).production_problems())


def test_complete_production_settings_pass():
    settings = make()
    assert settings.is_production and settings.production_problems() == []
    settings.require_production_ready()


def test_development_defaults_start_without_any_configuration(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    settings = Settings(_env_file=None, app_env=None, jwt_secret=DEFAULT_JWT_SECRET, database_url="sqlite:///./lostfound.db",
                        storage_backend="local", email_backend="console")
    assert not settings.is_production and settings.production_problems()  # the defaults are not production-safe...
    settings.require_production_ready()  # ...and development is allowed to use them


def test_render_is_production_unless_explicitly_marked_development(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    assert make(app_env=None).is_production
    assert not make(app_env="development").is_production
    with pytest.raises(ConfigurationError):
        make(app_env=None, jwt_secret=DEFAULT_JWT_SECRET).require_production_ready()


@pytest.mark.parametrize("overrides, expected", [
    ({"jwt_secret": DEFAULT_JWT_SECRET}, "JWT_SECRET"),
    ({"jwt_secret": "too-short"}, "JWT_SECRET"),
    ({"database_url": "sqlite:///./lostfound.db"}, "DATABASE_URL"),
    ({"cors_origins": "http://localhost:5173"}, "CORS_ORIGINS"),
    ({"cors_origins": "*"}, "CORS_ORIGINS"),
    ({"cors_origins": "https://*.vercel.example"}, "CORS_ORIGINS"),
    ({"cors_origins": "http://campuspulse.vercel.example"}, "CORS_ORIGINS"),
    ({"cors_origins": "https://campuspulse.vercel.example/browse"}, "CORS_ORIGINS"),
    ({"cors_origins": ""}, "CORS_ORIGINS"),
    ({"cors_origins": "https://other.vercel.example"}, "CORS_ORIGINS must include the origin of FRONTEND_URL"),
    ({"frontend_url": "http://localhost:5173"}, "FRONTEND_URL"),
    ({"frontend_url": "https://127.0.0.1"}, "FRONTEND_URL"),
    ({"storage_backend": "local"}, "STORAGE_BACKEND"),
    ({"s3_bucket": ""}, "S3_BUCKET"),
    ({"s3_secret_access_key": ""}, "S3_SECRET_ACCESS_KEY"),
    ({"s3_endpoint_url": "http://account-id.r2.example"}, "S3_ENDPOINT_URL"),
    ({"email_backend": "console"}, "EMAIL_BACKEND"),
    ({"smtp_host": ""}, "EMAIL_BACKEND"),
    ({"email_from": "CampusPulse <no-reply@localhost>"}, "EMAIL_FROM"),
])
def test_each_unsafe_production_setting_is_reported(overrides, expected):
    assert expected in problems(**overrides)
    with pytest.raises(ConfigurationError, match="Refusing to start"):
        make(**overrides).require_production_ready()


def test_the_error_lists_every_problem_and_no_setting_values():
    settings = make(jwt_secret="short-secret-value", database_url="sqlite:///./private-name.db", smtp_host="",
                    s3_secret_access_key="")
    with pytest.raises(ConfigurationError) as caught:
        settings.require_production_ready()
    message = str(caught.value)
    assert all(name in message for name in ("JWT_SECRET", "DATABASE_URL", "S3_SECRET_ACCESS_KEY", "EMAIL_BACKEND"))
    for value in ("short-secret-value", "private-name", PRODUCTION["s3_access_key_id"], "pw@"):
        assert value not in message


def test_provider_postgres_urls_use_the_installed_psycopg3_driver():
    for given in ("postgres://u:p@host.example/db", "postgresql://u:p@host.example/db",
                  "postgresql+psycopg://u:p@host.example/db"):
        settings = make(database_url=given)
        assert settings.database_url == "postgresql+psycopg://u:p@host.example/db"
        assert settings.production_problems() == []
    assert make(database_url="sqlite:///./lostfound.db").database_url == "sqlite:///./lostfound.db"  # unchanged


def test_cors_accepts_the_exact_origin_with_or_without_a_trailing_slash():
    settings = make(cors_origins=" https://campuspulse.vercel.example/ , https://www.campus.example ")
    assert settings.allowed_origins == ["https://campuspulse.vercel.example", "https://www.campus.example"]
    assert settings.production_problems() == []


def test_sender_can_be_set_as_email_from_or_smtp_from(monkeypatch):
    monkeypatch.delenv("EMAIL_FROM", raising=False)
    monkeypatch.setenv("SMTP_FROM", "CampusPulse <alias@mail.example>")
    assert Settings(_env_file=None).email_from == "CampusPulse <alias@mail.example>"
    monkeypatch.setenv("EMAIL_FROM", "CampusPulse <primary@mail.example>")
    assert Settings(_env_file=None).email_from == "CampusPulse <primary@mail.example>"


def test_cors_middleware_allows_only_the_configured_origin():
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.add_middleware(CORSMiddleware, allow_origins=make().allowed_origins, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])  # as app.main configures it
    client = TestClient(app)
    preflight = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    allowed = client.options("/api/items", headers={"Origin": "https://campuspulse.vercel.example", **preflight})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "https://campuspulse.vercel.example"
    for origin in ("https://evil.example", "https://campuspulse.vercel.example.evil.example", "http://campuspulse.vercel.example"):
        refused = client.options("/api/items", headers={"Origin": origin, **preflight})
        assert refused.status_code == 400 and "access-control-allow-origin" not in refused.headers
