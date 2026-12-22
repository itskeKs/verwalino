"""Password hashing (Argon2id) and server-side session management.

Session data is a signed JSON blob stored in an HTTP-only, Secure,
SameSite=lax cookie.  The server is the single source of truth for
`organization_id` and `user_id` -- never derived from client input.
Every token carries a random id (`jti`); signing out records the digest of
that id in `session_revocation` (architecture.md section 4.3).
"""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from app.core.config import SESSION_MAX_AGE_CEILING_SECONDS, settings

# ---------------------------------------------------------------------------
# Password hashing -- Argon2id (architecture.md section 4.3)
# ---------------------------------------------------------------------------
_ph = PasswordHasher()
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
MAX_EMAIL_LENGTH = 320


def hash_password(plain: str) -> str:
    return _ph.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, plain)
    except (InvalidHashError, VerificationError, VerifyMismatchError):
        return False


def password_needs_rehash(hashed: str) -> bool:
    return _ph.check_needs_rehash(hashed)


def validate_new_password(password: str) -> str:
    """Reject only newly set passwords outside the supported policy."""
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must be between {MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH} characters"
        )
    return password


def normalize_email(value: object) -> str:
    """Return the one accepted email representation for auth and persistence."""
    if not isinstance(value, str):
        raise ValueError("Email must be a string")
    normalized = value.strip().lower()
    if not 1 <= len(normalized) <= MAX_EMAIL_LENGTH:
        raise ValueError(f"Email must be between 1 and {MAX_EMAIL_LENGTH} characters")
    return normalized


# ---------------------------------------------------------------------------
# Server-side session serialization (signed cookie)
# ---------------------------------------------------------------------------
_serializer = URLSafeTimedSerializer(settings.session_secret)
_SALT = "hv-session"
# 16 random bytes, URL-safe base64 without padding: the id of one session, never reused.
_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{22}")
# A revocation outlives the longest a token can verify by this margin, so that a clock that differs a little between
# the application and the database never lets a row go while its token still verifies.
REVOCATION_CLOCK_MARGIN = timedelta(minutes=5)
# How long after its issue a token can verify under any maximum age the configuration accepts, and so how long a
# sign-out must be remembered: not the current maximum age, which an operator may raise later (issue #976).
REVOCATION_RETENTION = timedelta(seconds=SESSION_MAX_AGE_CEILING_SECONDS) + REVOCATION_CLOCK_MARGIN


def create_session_token(
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    session_version: int = 0,
) -> str:
    """Return a signed session token (cookie value)."""
    payload: dict[str, Any] = {
        "uid": str(user_id),
        "oid": str(organization_id),
        "jti": secrets.token_urlsafe(16),
    }
    if type(session_version) is not int or session_version < 0:
        raise ValueError("Invalid session generation")
    if session_version:
        payload["sv"] = session_version
    return _serializer.dumps(payload, salt=_SALT)


def _load_session_token(token: str, max_age: int) -> tuple[dict[str, Any], datetime] | None:
    """Verify signature, age and shape; return the claims and the moment the token was signed."""
    try:
        data, issued_at = _serializer.loads(
            token,
            salt=_SALT,
            max_age=max_age,
            return_timestamp=True,
        )
        # Validate expected keys. Tokens issued before the token id existed carry none and stay valid until they expire.
        if not isinstance(data, dict) or not {"uid", "oid"} <= set(data) <= {"uid", "oid", "sv", "jti"}:
            return None
        generation = data.get("sv", 0)
        if type(generation) is not int or generation < 0:
            return None
        if "jti" in data and not (isinstance(data["jti"], str) and _SESSION_ID.fullmatch(data["jti"])):
            return None
        user_id = data["uid"]
        organization_id = data["oid"]
        if not isinstance(user_id, str) or not isinstance(organization_id, str):
            return None
        uuid.UUID(user_id)
        uuid.UUID(organization_id)
        return data, issued_at
    except (BadSignature, SignatureExpired, KeyError, TypeError, ValueError, AttributeError):
        return None


def decode_session_token(token: str) -> dict[str, Any] | None:
    """Decode and verify a session token within the authentication window. Returns None on failure."""
    loaded = _load_session_token(token, settings.session_max_age_seconds)
    return loaded[0] if loaded else None


@dataclass(frozen=True)
class SessionToken:
    """A verified token: who it names, which session it is and until when a revocation of it has to be kept."""

    user_id: uuid.UUID
    organization_id: uuid.UUID
    session_version: int
    digest: bytes
    revoke_until: datetime


def _read_session_token(token: str, max_age: int) -> SessionToken | None:
    """Name a verified session within the given age limit."""
    loaded = _load_session_token(token, max_age)
    if loaded is None:
        return None
    data, issued_at = loaded
    # A token without an id (issued before ids existed) is identified by its signed part, "payload.timestamp" (the
    # text before the signature): unique per issue and unforgeable, and the same for every cookie text that verifies
    # as this token. The cookie text itself cannot name the session: the signature is decoded leniently, so extra "="
    # padding and the ignored low bits of its last character give other texts of the same token. Only a digest is
    # ever stored.
    identity = f"jti:{data['jti']}" if "jti" in data else f"signed:{token.rpartition('.')[0]}"
    return SessionToken(
        user_id=uuid.UUID(data["uid"]),
        organization_id=uuid.UUID(data["oid"]),
        session_version=data.get("sv", 0),
        digest=hashlib.sha256(identity.encode()).digest(),
        revoke_until=issued_at + REVOCATION_RETENTION,
    )


def read_session_token(token: str) -> SessionToken | None:
    """Name a verified session within the current configured authentication window."""
    return _read_session_token(token, settings.session_max_age_seconds)


def read_session_token_for_sign_out(token: str) -> SessionToken | None:
    """Name a verified session through the ceiling that determines revocation retention.

    The operator can change the authentication lifetime. Signing out must end a session
    even if restoring that lifetime later would make the token verify again.
    """
    return _read_session_token(token, SESSION_MAX_AGE_CEILING_SECONDS)
