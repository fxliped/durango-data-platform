from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# from functools import lru_cache

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
# 0 would be /durango, 1 would be /src, 2 would be the base
# do this bc for model_config, putting in ".env" expects the .env
# to be in current folder, but it is in the home folder


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_prefix="POSTGRES_", extra="ignore"
    )

    host: str = Field(default="localhost", min_length=1)
    port: int = 5432
    db: str
    user: str
    password: SecretStr

    # allows us to access a class method like a regular attribute
    # dynamically builds the url from other attributes
    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.user}:{self.password.get_secret_value()}"
            f"@{self.host}:{self.port}/{self.db}"
        )


class S3Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_prefix="S3_", extra="ignore"
    )

    endpoint_url: str | None = None  # MinIO: "http://localhost:9000"
    bucket: str
    access_key_id: SecretStr
    secret_access_key: SecretStr
    region: str = "us-east-1"

    # what does this do, why is this here, and what are these decorators
    @field_validator("endpoint_url")
    @classmethod
    def empty_means_aws(cls, v: str | None) -> str | None:
        return v or None


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_prefix="APP_", extra="ignore"
    )
    # what exactly is cors, is this middleware? what does the middleware in this project do for us
    cors_origins: list[str] = ["http://localhost:5173"]


class AuthSettings(BaseSettings):
    """The OIDC identity provider (Keycloak locally) that signs our access tokens."""

    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_prefix="AUTH_", extra="ignore"
    )

    # tokens must come from this issuer (its /.well-known/openid-configuration
    # tells us where the public signing keys live)...
    issuer: str = "http://localhost:8080/realms/durango"
    # ...and be meant for this API (the token's `aud` claim)
    audience: str = "durango-api"


class QueueSettings(BaseSettings):
    """The job queue: Celery workers take background jobs from a Redis broker."""

    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_prefix="CELERY_", extra="ignore"
    )

    # where jobs wait until a worker picks them up (Redis database 0)
    broker_url: str = "redis://localhost:6379/0"
    # a job running longer than this gets SoftTimeLimitExceeded (it can clean up)...
    soft_time_limit_seconds: int = 10 * 60
    # ...and past this the worker process is killed (for jobs stuck in C code)
    time_limit_seconds: int = 12 * 60
    # how many times a job is retried after a transient error (S3/DB/network/AI)
    max_retries: int = 5
    # image extraction (one Claude call per job) on the "images" queue
    image_soft_time_limit_seconds: int = 5 * 60
    image_time_limit_seconds: int = 6 * 60
    # Celery rate limit per worker process, e.g. "30/m"; tune to the API tier
    image_rate_limit: str = "30/m"


@lru_cache
def get_queue_settings() -> QueueSettings:
    return QueueSettings()


# Effort levels the API accepts in `output_config.effort`
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class AISettings(BaseSettings):
    """Claude-based extraction from images (tables in photos of field forms, etc.)."""

    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_prefix="AI_", extra="ignore"
    )

    # Off by default: turning it on sends uploaded images to Anthropic's API, so a
    # team has to decide that on purpose (see the README's "AI extraction" section)
    extraction_enabled: bool = False
    # Claude Opus 5.6 requires 30-day data retention on the Anthropic org. Orgs on
    # zero data retention (ZDR) get a 400 on every request: set "claude-opus-5-5".
    model: str = "claude-opus-5-6"
    # Thinking can't be turned off on Opus 5.6; effort is the depth/cost control.
    # The API default is "medium", but we set it explicitly so it's visible here.
    effort: Effort = "medium"
    # Output budget per request. The call streams, so a large value can't hit an
    # HTTP timeout; thinking tokens count toward it too.
    max_output_tokens: int = 32000
    # Claude's high-resolution vision limits (Claude 4.7 and later): bigger images
    # get downscaled by the API anyway, so we downscale first and send fewer bytes
    max_image_edge_px: int = 2576
    max_image_tokens: int = 4784
    # Decompression-bomb guard: a tiny PNG can declare billions of pixels
    max_image_pixels: int = 60_000_000
    # Don't even download a raw upload bigger than this for extraction
    max_image_bytes: int = 50 * 1024 * 1024


@lru_cache
def get_ai_settings() -> AISettings:
    return AISettings()


@lru_cache
def get_auth_settings() -> AuthSettings:
    return AuthSettings()


@lru_cache
def get_app_settings() -> AppSettings:
    return AppSettings()


# always returns the value that was returned the first time
# but here it always returns the same value (bc no args)
@lru_cache
def get_s3_settings() -> S3Settings:
    return S3Settings()  # pyright: ignore[reportCallIssue] (values come from env/.env)


settings = Settings()  # pyright: ignore[reportCallIssue] (values come from env/.env)
