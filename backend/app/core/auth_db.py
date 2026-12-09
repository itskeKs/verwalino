"""Typed access to the narrowly scoped runtime-auth database functions."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session_factory, set_tenant_context
from app.core.security import REVOCATION_RETENTION, SessionToken

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoginPrincipal:
    user_id: uuid.UUID
    organization_id: uuid.UUID
    password_hash: str
    is_active: bool
    role: str
    session_version: int


async def lookup_login_principal(
    session: AsyncSession, email: str
) -> LoginPrincipal | None:
    result = await session.execute(
        text("SELECT * FROM public.app_auth_lookup_versioned(:email)"), {"email": email}
    )
    row = result.mappings().one_or_none()
    if row is None:
        return None
    return LoginPrincipal(
        user_id=row["user_id"],
        organization_id=row["organization_id"],
        password_hash=row["password_hash"],
        is_active=row["is_active"],
        role=row["role"],
        session_version=row["session_version"],
    )


async def validate_session_principal(
    session: AsyncSession, user_id: uuid.UUID, organization_id: uuid.UUID, session_version: int = 0
) -> str | None:
    result = await session.execute(
        text("SELECT * FROM public.app_validate_session_versioned(:user_id, :organization_id, :session_version)"),
        {"user_id": user_id, "organization_id": organization_id, "session_version": session_version},
    )
    return result.scalar_one_or_none()


# One run of the cleanup removes at most this many expired rows of one organization, so its cost is bounded however
# large the backlog: the lifecycle guard trigger fires once per deleted row (about 33 microseconds each, 3.3 s for
# 100,000 rows), so a run costs a few tens of milliseconds. A sign-out adds one row and removes up to this many, so the
# backlog of an organization that signs out at all shrinks; a dormant one keeps its rows until its next sign-out or
# its erasure (the retention catalog removes them with the organization).
REVOCATION_PURGE_BATCH = 500

# A row has served its purpose when its own expiry has passed (the delete policy of the runtime role lets exactly such
# rows go) and a full retention has passed since it was recorded: a token is issued before it is signed out, so it
# cannot verify under any permitted maximum age after that. The second condition also holds back a row written
# before the retention was prolonged, whose own expiry is the shorter, old one. Oldest first, by the expiry index.
_PURGE_EXPIRED_REVOCATIONS = text("""
    DELETE FROM public.session_revocation
    WHERE (organization_id, token_digest) IN (
        SELECT organization_id, token_digest FROM public.session_revocation
        WHERE organization_id = :org AND expires_at < now()
          AND created_at < now() - make_interval(secs => :retention)
        ORDER BY expires_at
        LIMIT :batch)
""")

# The user is read from the organization's own table, so a token that names no user (deleted since) records nothing,
# and nothing is written once the organization is erased: its sessions cannot be used any more (and the lifecycle
# guard would refuse the row). A second sign-out of the same session changes nothing.
_REVOKE_SESSION = text("""
    INSERT INTO public.session_revocation (organization_id, user_id, token_digest, expires_at)
    SELECT u.organization_id, u.id, CAST(:digest AS bytea), CAST(:expires_at AS timestamptz)
    FROM public."user" u
    WHERE u.organization_id = :org AND u.id = :uid
      AND NOT EXISTS (SELECT 1 FROM public.organization_deletion d
                      WHERE d.organization_id = :org AND d.status = 'deleted_pending_retention')
    ON CONFLICT (organization_id, token_digest) DO NOTHING
""")


async def revoke_session(session: AsyncSession, token: SessionToken) -> None:
    """End exactly the session that `token` is: later requests with it are refused, every other session of the user
    (and the user's session generation) stays as it was. Idempotent."""
    await set_tenant_context(session, token.organization_id)
    await session.execute(
        text("SELECT set_config('app.current_user_id', :actor, true)"), {"actor": str(token.user_id)}
    )
    await session.execute(
        _REVOKE_SESSION,
        {"org": token.organization_id, "uid": token.user_id, "digest": token.digest,
         "expires_at": token.revoke_until},
    )


async def delete_expired_revocations(session: AsyncSession, organization_id: uuid.UUID) -> int:
    """Remove one bounded batch of the organization's finished revocations in the caller's transaction (whose tenant
    context must be set); returns how many were removed."""
    result = await session.execute(
        _PURGE_EXPIRED_REVOCATIONS,
        {"org": organization_id, "retention": REVOCATION_RETENTION.total_seconds(), "batch": REVOCATION_PURGE_BATCH},
    )
    return result.rowcount


async def purge_expired_revocations(organization_id: uuid.UUID) -> None:
    """Bounded cleanup after the sign-out's own transaction has committed: a separate transaction that gives up
    quickly instead of waiting for locks, and whose failure never touches the sign-out (the next one tries again).
    Three failures are logged, not raised: a refused statement (`DBAPIError`), no free connection in the pool in
    time (`sqlalchemy.exc.TimeoutError`) and a connection that cannot be made (`OSError`, which the driver raises
    before any `DBAPIError` exists). Any other exception escapes: a defect, and also the server's refusal of a new
    connection (asyncpg `TooManyConnectionsError`, `CannotConnectNowError`), which is none of the three types."""
    try:
        async with get_session_factory()() as session, session.begin():
            await session.execute(text("SET LOCAL lock_timeout='100ms'"))
            await session.execute(text("SET LOCAL statement_timeout='1s'"))
            await set_tenant_context(session, organization_id)
            await delete_expired_revocations(session, organization_id)
    except (DBAPIError, PoolTimeoutError, OSError) as error:
        # The type names the cause and nothing else is written (a driver message can carry data, and a warning is not
        # scrubbed); the module is part of it because the pool's TimeoutError and the builtin one share a name.
        logger.warning(
            "Session revocation cleanup failed organization_id=%s error=%s",
            organization_id, f"{type(error).__module__}.{type(error).__qualname__}",
        )
