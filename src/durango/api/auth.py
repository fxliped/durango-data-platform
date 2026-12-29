"""Who is calling? Verify the access token (a JWT signed by our identity provider)
and load, or create on first sign-in, the matching row in `users`.

The API never sees passwords or Google/GitHub credentials: the identity provider
(Keycloak locally) handles sign-in and gives the browser a short-lived token.
"""

from functools import lru_cache
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from durango.api.deps import DbSession
from durango.config import get_auth_settings
from durango.db import models

# auto_error=False: we raise our own 401 so every auth failure looks the same.
# It also adds the "Authorize" button to /docs.
bearer = HTTPBearer(auto_error=False)


@lru_cache
def get_jwks_client() -> jwt.PyJWKClient:
    """The provider's public signing keys, found through OIDC discovery.

    Cached, so discovery runs once per process; PyJWKClient caches the keys
    themselves and refetches when it sees a new key id (key rotation).
    """
    issuer = get_auth_settings().issuer
    resp = httpx.get(f"{issuer}/.well-known/openid-configuration", timeout=5)
    resp.raise_for_status()
    return jwt.PyJWKClient(resp.json()["jwks_uri"], cache_keys=True)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def verify_token(token: str) -> dict[str, Any]:
    """Check signature, issuer, audience, and expiry. Returns the token's claims."""
    settings = get_auth_settings()
    try:
        signing_key = get_jwks_client().get_signing_key_from_jwt(token)
        claims: dict[str, Any] = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],  # never let the token pick its own algorithm
            audience=settings.audience,
            issuer=settings.issuer,
            options={"require": ["exp", "iat", "sub"]},
            leeway=30,  # tolerate small clock differences between servers
        )
    except (httpx.HTTPError, jwt.PyJWKClientConnectionError) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="Sign-in service unavailable"
        ) from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized("Invalid or expired token") from exc
    return claims


def _claim_pre_auth_account(
    db: DbSession, subject: str, email: str
) -> models.User | None:
    """Accounts created before sign-in existed have the placeholder subject
    `legacy:<id>`. The first person to sign in with that email, verified by the
    identity provider, takes the account over (and keeps its uploads)."""
    user = db.scalars(
        select(models.User).where(
            models.User.email == email,
            models.User.auth_subject.startswith("legacy:"),
        )
    ).first()
    if user is not None:
        user.auth_subject = subject
        db.commit()
    return user


def get_current_user(
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> models.User:
    if credentials is None:
        raise _unauthorized("Not signed in")
    claims = verify_token(credentials.credentials)

    email = claims.get("email")
    if not email:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail="Your account has no email address"
        )
    subject: str = claims["sub"]
    username: str = claims.get("preferred_username") or email

    user = db.scalars(
        select(models.User).where(models.User.auth_subject == subject)
    ).first()
    if user is None and claims.get("email_verified") is True:
        user = _claim_pre_auth_account(db, subject, email)
    if user is None:
        # First sign-in. ON CONFLICT DO NOTHING: the browser often fires several
        # requests at once, and only one of them may create the row.
        try:
            db.execute(
                insert(models.User)
                .values(auth_subject=subject, email=email, username=username)
                .on_conflict_do_nothing(index_elements=["auth_subject"])
            )
            db.commit()
        except IntegrityError as exc:  # email or username taken by another account
            db.rollback()
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail=(
                    "This email already belongs to another Durango account. "
                    "Sign in the way you did before."
                ),
            ) from exc
        user = db.scalars(
            select(models.User).where(models.User.auth_subject == subject)
        ).one()
    if (user.email, user.username) != (email, username):
        # the identity provider is the source of truth for profile fields
        user.email = email
        user.username = username
        db.commit()
    return user


CurrentUser = Annotated[models.User, Depends(get_current_user)]
