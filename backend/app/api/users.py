"""User endpoints -- CRUD within the current organization."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr, field_validator, model_validator
from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.tenant import AuthContext, get_current_user, get_db, require_admin_dep
from app.core.live_principal import require_live_principal
from app.core.auth_db import validate_session_principal
from app.core.deployment_policy import RateLimitRules, get_deployment_policy
from app.core.rate_limit import ThrottleAttempt, ThrottleRequest, check_and_record, throttled
from app.core.security import hash_password, normalize_email, validate_new_password
from app.core.rbac import Role
from app.repositories.user_repo import UserRepository
from app.repositories.membership_repo import MembershipRepository
from app.models.user import User
from app.models.membership import Membership
from app.models.audit_event import AuditEvent
from app.repositories.audit_repo import AuditRepository as CanonicalAuditRepository

from app.repositories.pagination import Page, PageQuery, german_order, page_query, page_rows

router = APIRouter(prefix="/api/users", tags=["users"])

# Generic receipt for a taken sign-in address: identical for a duplicate in
# the own organization and for an address held by another organization, so
# the response never reveals where an address is used (issue #134).
SIGNIN_ADDRESS_TAKEN = "Diese E-Mail-Adresse kann nicht verwendet werden."

# Every refusal above is a probe of the sign-in addresses of the whole instance
# (issue #562): after 20 refused creations within ten minutes the acting
# administrator waits ten minutes. The invitation route (issue #940) counts its
# refusals into the same count. Documented constants, the same in both
# deployment modes; the IP and cleanup fields are unused by this scope.
USER_CREATE_REFUSAL_RULES = RateLimitRules(
    ip_failures=20, email_failures=20, window_minutes=10, lockout_minutes=10, lockout_multiplier=1,
    max_lockout_minutes=10, lockout_decay_minutes=10, cleanup_every=100, cleanup_batch_size=100,
)
# The same refusals are counted per organization too (issue #974), so that further
# administrator accounts cannot multiply the bound: administrators of one organization
# share these 20 refusals within ten minutes. Its own constant, deliberately the same
# numbers; the wait is the same ten minutes.
USER_CREATE_ORGANIZATION_REFUSAL_RULES = RateLimitRules(
    ip_failures=20, email_failures=20, window_minutes=10, lockout_minutes=10, lockout_multiplier=1,
    max_lockout_minutes=10, lockout_decay_minutes=10, cleanup_every=100, cleanup_batch_size=100,
)
USER_CREATE_WAIT = "Zu viele abgelehnte Versuche, einen Benutzer anzulegen. Bitte versuchen Sie es später erneut."


class UserOut(BaseModel):
    id: str
    email: str
    display_name: str
    is_active: bool
    role: Role | None = None

    model_config = {"from_attributes": True}


class UserCreate(BaseModel):
    email: str
    password: str
    display_name: str = ""
    role: str = "CLERK"

    @field_validator("email", mode="before")
    @classmethod
    def email_has_canonical_form(cls, value: object) -> str:
        return normalize_email(value)

    @field_validator("password")
    @classmethod
    def password_matches_policy(cls, value: str) -> str:
        return validate_new_password(value)


class UserPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role | None = None
    is_active: StrictBool | None = None

    @model_validator(mode="after")
    def require_changes(self):
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("Provide role and/or is_active with a non-null value")
        return self


class PasswordReset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: StrictStr

    @field_validator("password")
    @classmethod
    def password_matches_policy(cls, value: str) -> str:
        return validate_new_password(value)


async def user_admin_db(
    auth: AuthContext = Depends(require_admin_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AsyncSession:
    # Acquire exclusive first: never upgrade a shared ACL lock after row locks.
    await require_live_principal(db, auth, writer=False, exclusive=True, administrator=True)
    if await validate_session_principal(db, auth.user_id, auth.organization_id, auth.session_version) is None:
        raise HTTPException(401, "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an.")
    return db


def user_out(user: User, role: str | None) -> UserOut:
    return UserOut(id=str(user.id), email=user.email, display_name=user.display_name,
                   is_active=user.is_active, role=role if role in {item.value for item in Role} else None)


async def user_roles(db: AsyncSession, organization_id: uuid.UUID, users) -> dict:
    if not users:
        return {}
    rows = await db.execute(select(Membership.user_id, Membership.role).where(
        Membership.organization_id == organization_id,
        Membership.user_id.in_([user.id for user in users]),
    ))
    return dict(rows.all())


async def locked_target(db: AsyncSession, auth: AuthContext, user_id: uuid.UUID):
    user = await UserRepository(db, auth.organization_id).get_by_id_for_update(user_id)
    if user is None:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    membership = await db.scalar(select(Membership).where(
        Membership.organization_id == auth.organization_id,
        Membership.user_id == user_id,
    ).with_for_update().execution_options(populate_existing=True))
    if membership is None:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    return user, membership


async def audit_user(db: AsyncSession, auth: AuthContext, user_id: uuid.UUID,
                     action: str, payload: dict) -> None:
    await CanonicalAuditRepository(db, auth.organization_id).create(AuditEvent(
        actor_user_id=auth.user_id, entity_type="user", entity_id=user_id,
        action=action, payload_diff=payload,
    ))


@router.get("", response_model=list[UserOut])
async def list_users(
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    repo = UserRepository(db, auth.organization_id)
    users = await repo.list_all(german_order(User.display_name))
    roles = await user_roles(db, auth.organization_id, users)
    return [user_out(user, roles.get(user.id)) for user in users]


@router.get("/page", response_model=Page[UserOut])
async def page_users(
    eligible_for_scope: bool = False,
    query: PageQuery = Depends(page_query),
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    filters = (User.is_active.is_(True), exists(select(Membership.id).where(
        Membership.organization_id == User.organization_id, Membership.user_id == User.id))) if eligible_for_scope else ()
    items, cursor = await page_rows(db, auth, User, User.display_name, [User.display_name, User.email], query,
        filters=filters, context='scope-eligible' if eligible_for_scope else '')
    roles = await user_roles(db, auth.organization_id, items)
    return Page(items=[user_out(user, roles.get(user.id)) for user in items], next_cursor=cursor)


@router.get("/{user_id}", response_model=UserOut)
async def get_user(
    user_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    repo = UserRepository(db, auth.organization_id)
    user = await repo.get_by_id(user_id)
    if user is None:
        # Return 404, not 403, to avoid revealing existence (architecture.md 7.4)
        raise HTTPException(status_code=404, detail="Benutzer nicht gefunden.")
    roles = await user_roles(db, auth.organization_id, [user])
    return user_out(user, roles.get(user.id))


def refusal(status_code: int, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    """Answer a refusal instead of raising it, so that the request transaction commits.

    A raised HTTPException rolls the transaction back and takes the count of the
    refusal with it. The answer is the one the HTTP error handler builds.
    """
    return JSONResponse(status_code=status_code, content={"detail": detail}, headers=headers)


@dataclass
class AddressAttempt:
    """The counts one attempt to use a sign-in address holds: the administrator's and the organization's."""

    reservations: list[ThrottleAttempt]

    async def record_failure(self) -> None:
        for reservation in self.reservations:
            await reservation.record_failure()

    async def refund_reservation(self) -> None:
        for reservation in self.reservations:
            await reservation.refund_reservation()


def wait_response(waiting: list[ThrottleAttempt], wait_detail: str) -> JSONResponse:
    """The 429 until every count that refuses has room again."""
    seconds = 1
    for attempt in waiting:
        row = attempt.rows[0]
        locked = row["locked_until"] is not None and row["locked_until"] > attempt.now
        ends = row["locked_until"] if locked else row["window_start"] + timedelta(minutes=attempt.rules.window_minutes)
        seconds = max(seconds, math.ceil((ends - attempt.now).total_seconds()))
    return refusal(429, wait_detail, {"Retry-After": str(seconds)})


async def admit_address_attempt(
    db: AsyncSession, auth: AuthContext, throttle: ThrottleRequest, wait_detail: str = USER_CREATE_WAIT
) -> tuple[AddressAttempt, JSONResponse | None]:
    """Reserve one attempt to use a sign-in address; the wait when none is left.

    Creating a user and inviting one are such attempts and share two counts: the
    acting administrator's and the organization's (the administrator's colleagues
    share the second), so that using both routes, or more administrator accounts,
    does not multiply the bound.

    Runs on the request's own connection, under the organization's exclusive lock,
    which also serializes the creations of the organization's administrators: a
    second pooled connection while that one is held can deadlock the pool (issue
    #562). Both reservations are taken under that one lock. The keys are the
    administrator's user id and the organization of the session, never the address:
    the wait is the same for a taken, a foreign and a free address.

    A request that is answered with a wait refuses nothing a count is about, so it
    gives back the reservation of every count that still had room and leaves only
    the counts that refused it: one administrator who keeps asking cannot use up the
    organization's count, nor the organization's wait the administrator's.
    """
    reservations = [
        await check_and_record(
            db, throttle.scope, {"email": f"{auth.user_id}@user-create.invalid"},
            USER_CREATE_REFUSAL_RULES, request_id=throttle.request_id,
        ),
        await check_and_record(
            db, throttle.scope, {"email": f"{auth.organization_id}@user-create-organization.invalid"},
            USER_CREATE_ORGANIZATION_REFUSAL_RULES, request_id=throttle.request_id,
        ),
    ]
    waiting = [reservation for reservation in reservations if not reservation.allowed]
    if not waiting:
        return AddressAttempt(reservations), None
    for reservation in reservations:
        if reservation.allowed:
            await reservation.refund_reservation()
    return AddressAttempt(reservations), wait_response(waiting, wait_detail)


async def add_user(db: AsyncSession, auth: AuthContext, body: UserCreate) -> User | None:
    """Insert the user; None when the sign-in address is taken in any organization."""
    user_repo = UserRepository(db, auth.organization_id)

    # Check uniqueness
    if await user_repo.get_by_email(body.email) is not None:
        return None

    user = User(
        email=body.email,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        organization_id=auth.organization_id,
    )
    try:
        async with db.begin_nested():
            return await user_repo.create(user)
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "__cause__", None), "constraint_name", None)
        if getattr(exc.orig, "sqlstate", None) == "23505" and constraint in {
            "uq_user_org_email", "uq_user_signin_email"
        }:
            return None
        raise


@router.post("", response_model=UserOut, status_code=201)
async def create_user(
    body: UserCreate,
    auth: AuthContext = Depends(require_admin_dep),
    db: AsyncSession = Depends(user_admin_db),
    throttle: ThrottleRequest = Depends(throttled("user_create_refusal")),
):
    """Create a user -- OWNER_ADMIN only."""
    # Validate role
    if body.role not in {r.value for r in Role}:
        raise HTTPException(status_code=422, detail="Die Rolle ist ungültig. Bitte wählen Sie eine der angebotenen Rollen.")

    attempt, wait = await admit_address_attempt(db, auth, throttle)
    if wait is not None:
        return wait
    user = await add_user(db, auth, body)
    if user is None:
        await attempt.record_failure()
        return refusal(409, SIGNIN_ADDRESS_TAKEN)
    # A success refunds its own reservation and keeps the earlier refusals.
    await attempt.refund_reservation()

    # Create membership
    membership_repo = MembershipRepository(db, auth.organization_id)
    membership = Membership(
        organization_id=auth.organization_id,
        user_id=user.id,
        role=body.role,
    )
    await membership_repo.create(membership)

    await audit_user(db, auth, user.id, "CREATE", {
        "before": None, "after": {"role": membership.role, "is_active": user.is_active},
    })
    return user_out(user, membership.role)


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID,
    body: UserPatch,
    auth: AuthContext = Depends(require_admin_dep),
    db: AsyncSession = Depends(user_admin_db),
):
    user, membership = await locked_target(db, auth, user_id)
    if user_id == auth.user_id and (
        body.is_active is False or (body.role is not None and body.role != Role.OWNER_ADMIN)
    ):
        raise HTTPException(409, "Sie können Ihr eigenes Konto nicht deaktivieren und sich die Administratorrechte nicht selbst entziehen.")
    before = {"role": membership.role, "is_active": user.is_active}
    if body.role is not None:
        membership.role = body.role.value
    if body.is_active is not None:
        user.is_active = body.is_active
    await db.flush()
    await audit_user(db, auth, user_id, "UPDATE", {
        "before": before, "after": {"role": membership.role, "is_active": user.is_active},
    })
    return user_out(user, membership.role)


@router.post("/{user_id}/reset-password", status_code=204, response_class=Response)
async def reset_password(
    user_id: uuid.UUID,
    body: PasswordReset,
    auth: AuthContext = Depends(require_admin_dep),
    db: AsyncSession = Depends(user_admin_db),
):
    user, membership = await locked_target(db, auth, user_id)
    user.password_hash = hash_password(body.password)
    await db.flush()
    await audit_user(db, auth, user_id, "RESET_PASSWORD", {"action": "reset_password"})
    return Response(status_code=204)


@router.post("/{user_id}/reset-second-factor", status_code=204, response_class=Response)
async def reset_second_factor(
    user_id: uuid.UUID,
    auth: AuthContext = Depends(require_admin_dep),
    db: AsyncSession = Depends(user_admin_db),
):
    """Reset another user's second factor; the user enrols again at the next
    login. Audited. The delete runs through the 0188 definer function: RLS
    gives an OWNER_ADMIN no read or direct-delete access to a colleague's
    factor rows. In hosted mode the target's sessions end at once, so an
    account without a factor reaches the application only through the
    enrolment flow (issue #208, owner decision of 5 Nov 2026)."""
    user, membership = await locked_target(db, auth, user_id)
    await db.scalar(
        text("SELECT public.reset_second_factor(:org, :uid)"),
        {"org": str(auth.organization_id), "uid": str(user_id)},
    )
    if get_deployment_policy().deployment_mode == "hosted":
        # The trigger-owned session_version advances for exactly this user
        # (migration 0188), ending the target's sessions at once.
        await db.execute(
            text("SELECT set_config('app.second_factor_reset_user_id', :uid, true)"),
            {"uid": str(user_id)},
        )
        await db.execute(
            text('UPDATE "user" SET updated_at = now() WHERE id = :uid AND organization_id = :org'),
            {"uid": str(user_id), "org": str(auth.organization_id)},
        )
    await db.flush()
    await audit_user(db, auth, user_id, "RESET_SECOND_FACTOR", {"action": "reset_second_factor"})
    return Response(status_code=204)
