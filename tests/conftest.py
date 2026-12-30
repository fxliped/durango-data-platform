"""Shared test setup.

- A separate `<db>_test` database, rebuilt and migrated with Alembic once per test run.
- Every test runs inside a transaction that is rolled back afterwards, so tests never
  see each other's rows and the database is clean without truncating anything.
- Auth: tests sign their own tokens with a throwaway RSA key and the API is pointed
  at that key instead of the real identity provider, so no Keycloak is needed.
"""

import os
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from durango.api import auth
from durango.config import get_auth_settings, get_s3_settings, settings
from durango.db.database import get_db
from durango.extraction import pipeline
from durango.main import app
from durango.upload import processing, storage
from durango.worker import tasks

ROOT = Path(__file__).resolve().parents[1]
TEST_DB = f"{settings.db}_test"

TokenFactory = Callable[..., str]


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    """Create a fresh test database and run every migration on it, once per run."""
    url = make_url(settings.database_url)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{TEST_DB}"'))
    admin.dispose()

    test_engine = create_engine(url.set(database=TEST_DB))
    alembic_cfg = Config(str(ROOT / "alembic.ini"))
    with test_engine.begin() as conn:
        alembic_cfg.attributes["connection"] = conn  # env.py uses this connection
        command.upgrade(alembic_cfg, "head")
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session_factory(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Iterator[sessionmaker[Session]]:
    """Sessions bound to ONE connection whose transaction is rolled back after the test.

    `create_savepoint` turns the app's `db.commit()` into a SAVEPOINT release, so the
    code under test behaves normally while nothing is ever really committed.
    """
    with engine.connect() as conn:
        outer = conn.begin()
        factory = sessionmaker(bind=conn, join_transaction_mode="create_savepoint")
        # background jobs open their own sessions: give them this connection too
        monkeypatch.setattr(processing, "SessionLocal", factory)
        monkeypatch.setattr(tasks, "SessionLocal", factory)
        monkeypatch.setattr(pipeline, "SessionLocal", factory)
        yield factory
        outer.rollback()


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """A session for checking the database directly inside a test."""
    with session_factory() as session:
        yield session


@pytest.fixture(scope="session")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def make_token(
    signing_key: rsa.RSAPrivateKey, monkeypatch: pytest.MonkeyPatch
) -> TokenFactory:
    """Build signed access tokens, shaped like Keycloak's.

    `make_token(sub="u2", email="b@x.org")` for another user; pass a claim as None
    to leave it out, e.g. `make_token(email=None)`.
    """
    public_key = signing_key.public_key()
    jwks = SimpleNamespace(
        get_signing_key_from_jwt=lambda token: SimpleNamespace(key=public_key)
    )
    monkeypatch.setattr(auth, "get_jwks_client", lambda: jwks)

    def factory(key: rsa.RSAPrivateKey = signing_key, **overrides: Any) -> str:
        settings = get_auth_settings()
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": settings.issuer,
            "aud": settings.audience,
            "sub": "sub-ada",
            "email": "ada@example.com",
            "preferred_username": "ada",
            "iat": now,
            "exp": now + 300,
        } | overrides
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})

    return factory


@pytest.fixture
def client(
    session_factory: sessionmaker[Session], make_token: TokenFactory
) -> Iterator[TestClient]:
    """An API client signed in as Ada. Override per request with `headers=`."""

    def override_get_db() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    headers = {"Authorization": f"Bearer {make_token()}"}
    with TestClient(app, headers=headers) as test_client:  # `with` runs the lifespan
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def as_user(make_token: TokenFactory) -> Callable[[str], dict[str, str]]:
    """Headers for another signed-in user: `client.get(url, headers=as_user("bob"))`."""

    def headers(name: str) -> dict[str, str]:
        token = make_token(
            sub=f"sub-{name}", email=f"{name}@example.com", preferred_username=name
        )
        return {"Authorization": f"Bearer {token}"}

    return headers


@pytest.fixture
def user_id(client: TestClient) -> int:
    resp = client.get("/api/me")
    assert resp.status_code == 200, resp.text
    return int(resp.json()["id"])


@pytest.fixture
def real_s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fresh bucket on the real S3 server (RustFS) for one test, deleted after.

    For tests where DuckDB reads/writes S3 over HTTP itself, which moto can't fake.
    Skipped locally if the server is down; in CI (CI=true) that's a failure.
    """
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
    endpoint = get_s3_settings().endpoint_url
    try:
        httpx.get(f"{endpoint}/health", timeout=2)
    except httpx.HTTPError, TypeError:
        if os.environ.get("CI"):
            raise
        pytest.skip("S3 server not running (docker compose up -d)")

    bucket = f"test-{uuid.uuid4().hex[:12]}"
    monkeypatch.setenv("S3_BUCKET", bucket)
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
    s3 = storage.get_s3_client()
    s3.create_bucket(Bucket=bucket)
    yield
    for obj in s3.list_objects_v2(Bucket=bucket).get("Contents", []):
        s3.delete_object(Bucket=bucket, Key=obj["Key"])
    s3.delete_bucket(Bucket=bucket)
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
