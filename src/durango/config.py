from pathlib import Path

from fastapi import FastAPI
from pydantic import Field, SecretStr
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


# always returns the value that was returned the first time
# but here it always returns the same value (bc no args)
# @lru_cache
# def get_settings():
#     return durango.config.Settings()

settings = Settings()
app = FastAPI()

# maybe move this out, as config.py should only hold settings
# this would also expose database settings
# @app.get("/info")
# async def info():
#     return {
#         "host": settings.host,
#         "port": settings.port,
#         "db": settings.db
#     }
