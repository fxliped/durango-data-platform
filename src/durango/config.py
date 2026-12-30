from functools import lru_cache
from pathlib import Path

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
    # how many times a job is retried after a transient error (S3/DB/network)
    max_retries: int = 5


@lru_cache
def get_queue_settings() -> QueueSettings:
    return QueueSettings()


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
