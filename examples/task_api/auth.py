"""Token issue/validation and password verification for synthetic users."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

TTL_SECONDS = 300
ISSUER = "task-api"
AUDIENCE = "task-api-client"


def issue_token(identity: UUID, key: str) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": str(identity),
            "iat": now,
            "nbf": now,
            "exp": now + timedelta(seconds=TTL_SECONDS),
        },
        key,
        algorithm="HS256",
    )


def token_identity(token: str, key: str) -> UUID | None:
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=["HS256"],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["iss", "aud", "sub", "iat", "nbf", "exp"], "strict_aud": True},
        )
        if any(type(claims[name]) is not int for name in ("iat", "nbf", "exp")):
            return None
        return UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError):
        return None


def password_matches(encoded: str, password: str) -> bool:
    try:
        return PasswordHasher().verify(encoded, password)
    except VerificationError:
        return False
