"""Read-only API routes for approved property knowledge."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.live_principal import get_live_member_db
from app.core.tenant import AuthContext, get_current_user
from app.declarations.knowledge_schemas import (
    KnowledgeAnswerOut,
    KnowledgeQuestionRequest,
    KnowledgeSearchResponse,
    PropertyKnowledgeOverview,
    RuleOut,
)
from app.services.property_knowledge_service import (
    KnowledgeQueryBudgetExceeded,
    KnowledgeQueryUnavailable,
    PropertyKnowledgeNotFound,
    PropertyKnowledgeService,
    query_property_knowledge,
)

RuleStatus = Literal[
    "EFFECTIVE", "SUPERSEDED", "NEEDS_CLARIFICATION", "RETRACTED",
]
_HISTORY_STATUSES = frozenset(("SUPERSEDED", "RETRACTED"))
_PROPERTY_NOT_FOUND_DETAIL = "Objekt nicht gefunden."
# What the query service's refusal codes tell the person.
_QUESTION_REFUSALS = {
    "QA_CONCURRENCY_EXCEEDED": "Derzeit werden zu viele Fragen gleichzeitig beantwortet. "
                               "Bitte versuchen Sie es in Kürze erneut.",
    "QA_BUDGET_EXCEEDED": "Das Budget für Fragen an das Gebäudewissen reicht für diese Anfrage nicht aus. "
                          "Bitte stellen Sie eine kürzere Frage oder versuchen Sie es später erneut.",
    "QA_DISABLED": "Automatisierte Antworten sind für Ihre Organisation nicht eingeschaltet.",
    "QA_TEMPORARILY_UNAVAILABLE": "Die automatisierte Antwort ist vorübergehend nicht verfügbar. "
                                  "Bitte versuchen Sie es später erneut.",
}
_knowledge_provider_cache = None


@asynccontextmanager
async def _knowledge_router_lifespan(_app):
    try:
        yield
    finally:
        await close_knowledge_provider()


router = APIRouter(
    prefix="/api/properties",
    tags=["property-knowledge"],
    lifespan=_knowledge_router_lifespan,
)


def get_knowledge_provider(effective):
    """Construct one organization-bound client per question; never cache keys."""
    from app.declarations.provider_runtime import create_knowledge_provider
    return create_knowledge_provider(effective)


def get_knowledge_provider_source(request: Request):
    override = request.app.dependency_overrides.get(get_knowledge_provider)
    return (lambda effective: override()) if override is not None else get_knowledge_provider


async def close_knowledge_provider() -> None:
    """Compatibility shutdown hook: request clients close with their request."""
    return None


@router.get("/{property_id}/rules", response_model=list[RuleOut])
async def list_property_rules(
    property_id: uuid.UUID,
    status: list[RuleStatus] | None = Query(default=None),
    include_history: bool = False,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_live_member_db),
) -> list[RuleOut]:
    history_requested = include_history or bool(
        status and any(item in _HISTORY_STATUSES for item in status)
    )
    try:
        overview = await PropertyKnowledgeService(db, auth.organization_id).overview(
            property_id,
            include_history=history_requested,
        )
    except PropertyKnowledgeNotFound as exc:
        raise HTTPException(status_code=404, detail=_PROPERTY_NOT_FOUND_DETAIL) from exc

    rules = [rule for topic_rules in overview.rules_by_topic.values() for rule in topic_rules]
    if status is not None:
        rules = [rule for rule in rules if rule.status in status]
    return sorted(rules, key=lambda rule: (rule.topic, rule.title, rule.id))


@router.get("/{property_id}/knowledge", response_model=PropertyKnowledgeOverview)
async def get_property_knowledge(
    property_id: uuid.UUID,
    include_history: bool = False,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_live_member_db),
) -> PropertyKnowledgeOverview:
    try:
        return await PropertyKnowledgeService(db, auth.organization_id).overview(
            property_id,
            include_history=include_history,
        )
    except PropertyKnowledgeNotFound as exc:
        raise HTTPException(status_code=404, detail=_PROPERTY_NOT_FOUND_DETAIL) from exc


@router.get("/{property_id}/knowledge/search", response_model=KnowledgeSearchResponse)
async def search_property_knowledge(
    property_id: uuid.UUID,
    q: str = Query(...),
    limit: int = Query(default=20, ge=1, le=50),
    include_history: bool = False,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_live_member_db),
) -> KnowledgeSearchResponse:
    try:
        return await PropertyKnowledgeService(db, auth.organization_id).search(
            property_id,
            q,
            limit=limit,
            include_history=include_history,
        )
    except PropertyKnowledgeNotFound as exc:
        raise HTTPException(status_code=404, detail=_PROPERTY_NOT_FOUND_DETAIL) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Bitte geben Sie einen Suchbegriff ein.") from exc


@router.post("/{property_id}/knowledge/query", response_model=KnowledgeAnswerOut)
async def query_property_knowledge_endpoint(
    property_id: uuid.UUID,
    body: KnowledgeQuestionRequest,
    auth: AuthContext = Depends(get_current_user),
    provider_source=Depends(get_knowledge_provider_source),
) -> KnowledgeAnswerOut:
    """Bounded Q&A; no request-scoped database session crosses the provider call."""
    try:
        return await query_property_knowledge(
            organization_id=auth.organization_id,
            actor_user_id=auth.user_id,
            session_version=auth.session_version,
            property_id=property_id,
            question=body,
            provider_factory=provider_source,
        )
    except PropertyKnowledgeNotFound as exc:
        raise HTTPException(status_code=404, detail=_PROPERTY_NOT_FOUND_DETAIL) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Die Frage konnte so nicht verarbeitet werden. Bitte stellen Sie eine kürzere oder genauere Frage mit höchstens 1.000 Zeichen.") from exc
    except KnowledgeQueryBudgetExceeded as exc:
        raise HTTPException(status_code=429, detail={"code": str(exc), "message": _QUESTION_REFUSALS[str(exc)]}) from exc
    except KnowledgeQueryUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": _QUESTION_REFUSALS[exc.code]},
            headers={"Retry-After": "30"} if exc.code == "QA_TEMPORARILY_UNAVAILABLE" else None,
        ) from exc
