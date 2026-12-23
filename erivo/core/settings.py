from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from erivo.core.lite import persistent_secret


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    LITE_DATA_DIR: Path | None = None
    PRODUCTION: bool = False
    SECRET_KEY: str = "development-only-change-me"
    PUBLIC_URL: str = "http://localhost:8000"

    DATABASE_URL: str = "postgresql+asyncpg://erivo:erivo@localhost:5432/erivo"
    DB_POOL_SIZE: int = Field(default=5, ge=1)
    VALKEY_URL: str = "redis://localhost:6379/0"

    SERVER_ROLE: Literal["api", "worker", "beat", "all"] = "all"
    HOST: str = "0.0.0.0"
    PORT: int = Field(default=8000, ge=1, le=65535)
    SERVER_WORKERS: int = Field(default=1, ge=1, le=64)

    FRONTEND_ORIGINS: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    ENABLE_USER_REGISTRATION: bool = False
    ENABLE_DOCS: bool = True
    METRICS_TOKEN: str = ""
    ALLOW_PRIVATE_WEBHOOKS: bool = False

    OIDC_ISSUER: str = ""
    OIDC_CLIENT_ID: str = ""
    OIDC_CLIENT_SECRET: str = ""
    SAML_ENTITY_ID: str = ""
    SAML_SSO_URL: str = ""
    SAML_IDP_CERT: str = ""

    AI_BASE_URL: str = ""
    AI_API_KEY: str = ""
    AI_MODEL: str = ""
    AI_AUTO_INVESTIGATE: bool = False

    AUTOFIX_GITHUB_BINDINGS: dict[int, tuple[int, int]] = Field(
        default_factory=dict[int, tuple[int, int]]
    )
    AUTOFIX_PROFILES: dict[str, dict[str, str]] = Field(default_factory=dict)
    AUTOFIX_GITHUB_APP_ID: int = 0
    AUTOFIX_GITHUB_PRIVATE_KEY: str = Field(default="", repr=False)
    AUTOFIX_COMPATIBLE_URL: str = ""
    AUTOFIX_GATEWAY_URL: str = ""
    AUTOFIX_NAMESPACE: str = "erivo-autofix"
    AUTOFIX_KUBE_API: str = "https://kubernetes.default.svc"
    AUTOFIX_TOKEN_FILE: str = "/var/run/secrets/kubernetes.io/serviceaccount/token"
    AUTOFIX_CA_FILE: str = "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
    AUTOFIX_RUNTIME_CLASS: str | None = None
    AUTOFIX_BATCH_LIMIT: int = Field(default=5, ge=1, le=25)
    AUTOFIX_CONCURRENCY: int = Field(default=2, ge=1, le=10)
    AUTOFIX_INTERVAL_MINUTES: int = Field(default=15, ge=1, le=1440)

    EMAIL_URL: str = ""
    FILE_STORAGE: Literal["local", "s3"] = "local"
    FILE_STORAGE_PATH: str = "./data"
    S3_ENDPOINT: str | None = None
    S3_BUCKET: str = "erivo"
    S3_ACCESS_KEY: str | None = None
    S3_SECRET_KEY: str | None = None

    INGEST_MAX_ENVELOPE_BYTES: int = 20 * 1024 * 1024
    INGEST_MAX_EVENT_BYTES: int = 1024 * 1024
    INGEST_MAX_ATTACHMENT_BYTES: int = 20 * 1024 * 1024
    INGEST_BUFFER_HIGH_WATERMARK: int = Field(default=200000, ge=1)

    PIPELINE_BATCH_SIZE: int = Field(default=500, ge=1)
    PIPELINE_BATCH_MAX_WAIT_MS: int = Field(default=100, ge=0)
    PIPELINE_MAX_DELIVERIES: int = Field(default=5, ge=1)
    FINGERPRINT_CACHE_SIZE: int = Field(default=50000, ge=1)
    STORE_PER_ISSUE_HOURLY: int = Field(default=25, ge=0)
    TAG_VALUES_PER_KEY_CAP: int = Field(default=100, ge=1)

    EVENT_RETENTION_DAYS: int = Field(default=90, ge=1)
    REPLAY_RETENTION_DAYS: int | None = Field(default=None, ge=1)
    PROFILE_RETENTION_DAYS: int | None = Field(default=None, ge=1)
    ISSUE_RETENTION_DAYS: int = Field(default=180, ge=1)
    PARTITION_AHEAD_DAYS: int = Field(default=7, ge=1)

    SOURCEMAP_CACHE_BYTES: int = 64 * 1024 * 1024
    SESSION_TTL_SECONDS: int = 86400 * 7

    ANALYTICS_ENGINE: Literal["postgres", "duckdb"] = "postgres"

    @property
    def standalone(self) -> bool:
        return self.LITE_DATA_DIR is not None

    @model_validator(mode="before")
    @classmethod
    def docker_defaults(cls, values: dict[str, object]) -> dict[str, object]:
        if "DATABASE_URL" in values:
            return {**values, "LITE_DATA_DIR": None}
        directory = values.get("LITE_DATA_DIR")
        if not directory:
            return values
        path = Path(str(directory))
        defaults = {
            **values,
            "DATABASE_URL": f"sqlite+aiosqlite:///{path / 'erivo.db'}",
            "VALKEY_URL": "",
            "FILE_STORAGE_PATH": str(path),
        }
        if "SECRET_KEY" not in values:
            defaults["SECRET_KEY"] = persistent_secret(path)
        return defaults

    @property
    def lite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")

    @field_validator("AUTOFIX_COMPATIBLE_URL")
    @classmethod
    def compatible_endpoint(cls, value: str) -> str:
        url = urlsplit(value)
        if value and (
            url.scheme not in ("https", "http")
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
        ):
            raise ValueError("Use an HTTP(S) model endpoint without credentials, query or fragment")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_analytics(self) -> "Settings":
        if self.lite and self.ANALYTICS_ENGINE == "duckdb":
            raise ValueError("ANALYTICS_ENGINE=duckdb is not supported with SQLite")
        return self

    @model_validator(mode="after")
    def validate_production(self) -> "Settings":
        if not self.PRODUCTION:
            return self
        url = urlsplit(self.PUBLIC_URL)
        if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
            raise ValueError("Use an HTTPS origin for PUBLIC_URL in production")
        if url.path not in ("", "/"):
            raise ValueError("PUBLIC_URL must have no subpath")
        if len(self.SECRET_KEY.strip()) < 32:
            raise ValueError("Generate a long random SECRET_KEY for production")
        if self.lite or not self.VALKEY_URL:
            raise ValueError("PostgreSQL and Valkey are required for production")
        password = urlsplit(self.DATABASE_URL).password
        if not password or password == "erivo":
            raise ValueError("Configure a non-default database password for production")
        if self.ALLOW_PRIVATE_WEBHOOKS or "*" in self.FRONTEND_ORIGINS:
            raise ValueError("Restrict outbound requests and frontend origins for production")
        return self
