"""Token verification and first-sign-in user creation."""

from collections.abc import Callable

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from durango.api import auth
from durango.api.auth import get_jwks_client  # the real one, before tests patch it
from durango.db import models

TokenFactory = Callable[..., str]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def legacy_user(db: Session, email: str) -> models.User:
    """A user row as created before sign-in existed (see the auth_subject migration)."""
    user = models.User(auth_subject="legacy:old", email=email, username="old_name")
    db.add(user)
    db.commit()
    return user


def test_verified_email_claims_pre_auth_account(
    client: TestClient, db: Session, make_token: TokenFactory
) -> None:
    old = legacy_user(db, "ada@example.com")
    token = make_token(email_verified=True)
    body = client.get("/api/me", headers=bearer(token)).json()
    assert body["id"] == old.id  # same account, uploads and all
    assert body["username"] == "ada"  # profile now follows the identity provider
    db.refresh(old)
    assert old.auth_subject == "sub-ada"


def test_unverified_email_cannot_claim_pre_auth_account(
    client: TestClient, db: Session, make_token: TokenFactory
) -> None:
    legacy_user(db, "ada@example.com")
    token = make_token(email_verified=False)
    assert client.get("/api/me", headers=bearer(token)).status_code == 409


def test_first_request_creates_the_user(client: TestClient) -> None:
    first = client.get("/api/me")
    assert first.status_code == 200
    assert first.json()["email"] == "ada@example.com"
    assert first.json()["username"] == "ada"
    assert client.get("/api/me").json()["id"] == first.json()["id"]  # same row


def test_profile_follows_the_identity_provider(
    client: TestClient, make_token: TokenFactory
) -> None:
    client.get("/api/me")
    token = make_token(email="ada@new.org", preferred_username="ada.l")
    body = client.get("/api/me", headers=bearer(token)).json()
    assert (body["email"], body["username"]) == ("ada@new.org", "ada.l")


def test_username_falls_back_to_email(
    client: TestClient, make_token: TokenFactory
) -> None:
    token = make_token(preferred_username=None)
    assert client.get("/api/me", headers=bearer(token)).json()["username"] == (
        "ada@example.com"
    )


def test_missing_token_is_401(client: TestClient) -> None:
    resp = client.get("/api/me", headers={"Authorization": ""})
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": 1},  # expired long ago
        {"aud": "some-other-api"},
        {"iss": "https://evil.example/realms/durango"},
        {"sub": None},
    ],
    ids=["expired", "wrong-audience", "wrong-issuer", "no-subject"],
)
def test_bad_claims_are_401(
    client: TestClient, make_token: TokenFactory, claims: dict[str, object]
) -> None:
    assert (
        client.get("/api/me", headers=bearer(make_token(**claims))).status_code == 401
    )


def test_token_signed_by_someone_else_is_401(
    client: TestClient, make_token: TokenFactory
) -> None:
    forger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert (
        client.get("/api/me", headers=bearer(make_token(key=forger))).status_code == 401
    )


def test_garbage_token_is_401(client: TestClient) -> None:
    assert client.get("/api/me", headers=bearer("not-a-jwt")).status_code == 401


def test_account_without_email_is_403(
    client: TestClient, make_token: TokenFactory
) -> None:
    assert (
        client.get("/api/me", headers=bearer(make_token(email=None))).status_code == 403
    )


def test_email_already_used_by_another_account_is_409(
    client: TestClient, make_token: TokenFactory
) -> None:
    client.get("/api/me")  # Ada exists with ada@example.com
    token = make_token(sub="sub-impostor", preferred_username="impostor")
    assert client.get("/api/me", headers=bearer(token)).status_code == 409


def test_identity_provider_down_is_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreachable() -> None:
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(auth, "get_jwks_client", unreachable)
    assert client.get("/api/me").status_code == 503


def test_discovery_finds_the_jwks_url(monkeypatch: pytest.MonkeyPatch) -> None:
    jwks_uri = "http://idp.test/realms/durango/protocol/openid-connect/certs"

    def fake_get(url: str, timeout: float) -> httpx.Response:
        assert url.endswith("/.well-known/openid-configuration")
        return httpx.Response(
            200, json={"jwks_uri": jwks_uri}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(auth.httpx, "get", fake_get)
    get_jwks_client.cache_clear()
    try:
        assert get_jwks_client().uri == jwks_uri
    finally:
        get_jwks_client.cache_clear()


def test_health_needs_no_sign_in(client: TestClient) -> None:
    assert client.get("/health", headers={"Authorization": ""}).status_code == 200
