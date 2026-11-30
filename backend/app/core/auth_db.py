"""Typed access to the narrowly scoped runtime-auth database functions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import set_tenant_context
from app.core.security import SessionToken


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


# An expired revocation has no effect (its token no longer verifies); the row policy lets the runtime role delete
# exactly those, so this statement is the whole cleanup. It runs where the table is written anyway, at sign-out.
_PURGE_EXPIRED_REVOCATIONS = text(
    "DELETE FROM public.session_revocation WHERE organization_id = :org AND expires_at < now()"
)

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
    await session.execute(_PURGE_EXPIRED_REVOCATIONS, {"org": token.organization_id})
    await session.execute(
        _REVOKE_SESSION,
        {"org": token.organization_id, "uid": token.user_id, "digest": token.digest,
         "expires_at": token.revoke_until},
    )
