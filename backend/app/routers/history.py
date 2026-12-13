"""Read saved gift sessions and record a user's final gift selection."""

import json
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, load_only

from app.database.connection import get_db
from app.core.timestamps import as_utc
from app.models.gift_debate_entry import GiftDebateEntry
from app.models.gift_selection import GiftSelection
from app.models.gift_session import GiftSession
from app.models.gift_suggestion import GiftSuggestion
from app.models.santa_verdict import SantaVerdict
from app.schemas.gift import (
    GiftHistoryDebateEntry,
    GiftHistoryDetail,
    GiftHistoryItem,
    GiftHistoryRecommendation,
    GiftHistoryResponse,
    GiftHistorySelection,
    GiftHistoryVerdict,
    GiftSelectionRequest,
    GiftSelectionResponse,
)

router = APIRouter(prefix="/api/gifts", tags=["gift history"])


def _parse_interests(value: str | None) -> list[str] | None:
    if value is None:
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return [value] if value else []
    if isinstance(parsed, list):
        return [interest for interest in parsed if isinstance(interest, str)]
    if isinstance(parsed, str):
        return [parsed] if parsed else []
    return []


@router.get("/history/{browser_session_id}", response_model=GiftHistoryResponse)
def get_gift_history(
    browser_session_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    database: Session = Depends(get_db),
) -> GiftHistoryResponse:
    """Return a paginated list of sessions owned by the supplied browser UUID."""
    browser_id = str(browser_session_id)
    total = database.scalar(
        select(func.count())
        .select_from(GiftSession)
        .where(GiftSession.browser_session_id == browser_id)
    ) or 0
    sessions = database.scalars(
        select(GiftSession)
        .options(
            load_only(
                GiftSession.id,
                GiftSession.recipient_name,
                GiftSession.relationship,
                GiftSession.recipient_interests,
                GiftSession.budget,
                GiftSession.currency,
                GiftSession.occasion,
                GiftSession.created_at,
            )
        )
        .where(GiftSession.browser_session_id == browser_id)
        .order_by(GiftSession.created_at.desc(), GiftSession.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    session_ids = [session.id for session in sessions]
    if not session_ids:
        return GiftHistoryResponse(
            browser_session_id=browser_session_id,
            total=total,
            items=[],
        )

    recommendation_counts = dict(
        database.execute(
            select(GiftSuggestion.session_id, func.count(GiftSuggestion.id))
            .where(GiftSuggestion.session_id.in_(session_ids))
            .group_by(GiftSuggestion.session_id)
        ).all()
    )
    latest_selection_ids = (
        select(func.max(GiftSelection.id).label("selection_id"))
        .where(GiftSelection.session_id.in_(session_ids))
        .group_by(GiftSelection.session_id)
        .subquery()
    )
    selection_rows = database.execute(
        select(
            GiftSelection.session_id,
            GiftSelection.selected_gift_id,
            GiftSuggestion.gift_name,
        )
        .join(latest_selection_ids, GiftSelection.id == latest_selection_ids.c.selection_id)
        .join(GiftSuggestion, GiftSuggestion.id == GiftSelection.selected_gift_id)
    ).all()
    selections_by_session = {
        row.session_id: (row.selected_gift_id, row.gift_name)
        for row in selection_rows
    }
    verdict_rows = database.execute(
        select(
            SantaVerdict.session_id,
            SantaVerdict.winning_elf,
            SantaVerdict.winning_gift_name,
        ).where(SantaVerdict.session_id.in_(session_ids))
    ).all()
    verdicts_by_session = {
        row.session_id: (row.winning_elf, row.winning_gift_name)
        for row in verdict_rows
    }

    items = []
    for session in sessions:
        selection = selections_by_session.get(session.id)
        verdict = verdicts_by_session.get(session.id)
        items.append(
            GiftHistoryItem(
                session_id=session.id,
                recipient_name=session.recipient_name,
                relationship=session.relationship,
                recipient_interests=_parse_interests(session.recipient_interests) or [],
                budget=session.budget,
                currency=session.currency,
                occasion=session.occasion,
                created_at=as_utc(session.created_at),
                number_of_recommendations=recommendation_counts.get(session.id, 0),
                selected_gift_id=selection[0] if selection else None,
                selected_gift_name=selection[1] if selection else None,
                winning_elf=verdict[0] if verdict else None,
                winning_gift_name=verdict[1] if verdict else None,
            )
        )
    return GiftHistoryResponse(
        browser_session_id=browser_session_id,
        total=total,
        items=items,
    )


@router.get(
    "/history/{browser_session_id}/{session_id}",
    response_model=GiftHistoryDetail,
)
def get_gift_history_detail(
    browser_session_id: UUID,
    session_id: int = Path(gt=0),
    database: Session = Depends(get_db),
) -> GiftHistoryDetail:
    """Return persisted session details only when owned by this browser UUID."""
    session = database.scalar(
        select(GiftSession)
        .options(
            load_only(
                GiftSession.id,
                GiftSession.browser_session_id,
                GiftSession.recipient_name,
                GiftSession.relationship,
                GiftSession.recipient_interests,
                GiftSession.budget,
                GiftSession.currency,
                GiftSession.occasion,
                GiftSession.additional_preferences,
                GiftSession.created_at,
            )
        )
        .where(
            GiftSession.id == session_id,
            GiftSession.browser_session_id == str(browser_session_id),
        )
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Gift session not found.")

    suggestion_rows = database.execute(
        select(
            GiftSuggestion.id,
            GiftSuggestion.elf_type,
            GiftSuggestion.gift_name,
            GiftSuggestion.description,
            GiftSuggestion.estimated_price,
            GiftSuggestion.reasoning,
            GiftSuggestion.matched_interests,
            GiftSuggestion.why_it_is_special,
            GiftSuggestion.image_url,
        )
        .where(GiftSuggestion.session_id == session.id)
        .order_by(GiftSuggestion.id)
    ).all()
    recommendations = [
        GiftHistoryRecommendation(
            gift_id=row.id,
            elf_type=row.elf_type,
            gift_name=row.gift_name,
            description=row.description,
            estimated_price=row.estimated_price,
            reasoning=row.reasoning,
            matched_interests=_parse_interests(row.matched_interests),
            why_it_is_special=row.why_it_is_special,
            image_url=row.image_url,
        )
        for row in suggestion_rows
    ]

    debate_rows = database.execute(
        select(
            GiftDebateEntry.elf_type,
            GiftDebateEntry.statement,
            GiftSuggestion.gift_name.label("defending_gift"),
            GiftDebateEntry.challenged_elf,
            GiftDebateEntry.challenge_reason,
        )
        .join(GiftSuggestion, GiftSuggestion.id == GiftDebateEntry.defending_gift_id)
        .where(GiftDebateEntry.session_id == session.id)
        .order_by(GiftDebateEntry.id)
    ).all()
    debate = [
        GiftHistoryDebateEntry(
            elf_type=row.elf_type,
            statement=row.statement,
            defending_gift=row.defending_gift,
            challenged_elf=row.challenged_elf,
            challenge_reason=row.challenge_reason,
        )
        for row in debate_rows
    ]

    verdict_record = database.scalar(
        select(SantaVerdict).where(SantaVerdict.session_id == session.id)
    )
    verdict = (
        GiftHistoryVerdict(
            winning_elf=verdict_record.winning_elf,
            winning_gift_id=verdict_record.winning_gift_id,
            winning_gift_name=verdict_record.winning_gift_name,
            verdict_title=verdict_record.verdict_title,
            verdict_reasoning=verdict_record.verdict_reasoning,
            why_this_gift_won=verdict_record.why_this_gift_won,
            why_other_gifts_were_not_selected=(
                verdict_record.why_other_gifts_were_not_selected
            ),
            santa_message=verdict_record.santa_message,
        )
        if verdict_record is not None
        else None
    )

    selection_row = database.execute(
        select(
            GiftSelection.selected_gift_id,
            GiftSuggestion.gift_name,
            GiftSelection.selected_at,
        )
        .join(GiftSuggestion, GiftSuggestion.id == GiftSelection.selected_gift_id)
        .where(GiftSelection.session_id == session.id)
        .order_by(GiftSelection.id.desc())
        .limit(1)
    ).one_or_none()
    selection = (
        GiftHistorySelection(
            selected_gift_id=selection_row.selected_gift_id,
            selected_gift_name=selection_row.gift_name,
            selected_at=selection_row.selected_at,
        )
        if selection_row is not None
        else None
    )

    return GiftHistoryDetail(
        session_id=session.id,
        recipient_name=session.recipient_name,
        relationship=session.relationship,
        recipient_interests=_parse_interests(session.recipient_interests) or [],
        budget=session.budget,
        currency=session.currency,
        occasion=session.occasion,
        additional_preferences=session.additional_preferences,
        created_at=as_utc(session.created_at),
        recommendations=recommendations,
        debate=debate,
        santa_verdict=verdict,
        selection=selection,
    )


@router.post(
    "/{session_id}/select",
    response_model=GiftSelectionResponse,
)
def select_gift(
    request: GiftSelectionRequest,
    session_id: int = Path(gt=0),
    database: Session = Depends(get_db),
) -> GiftSelectionResponse:
    """Select or replace the latest gift choice for an owned session."""
    session_exists = database.scalar(
        select(GiftSession.id).where(
            GiftSession.id == session_id,
            GiftSession.browser_session_id == str(request.browser_session_id),
        )
    )
    if session_exists is None:
        raise HTTPException(status_code=404, detail="Gift session not found.")

    suggestion = database.scalar(
        select(GiftSuggestion).where(
            GiftSuggestion.id == request.selected_gift_id,
            GiftSuggestion.session_id == session_id,
        )
    )
    if suggestion is None:
        raise HTTPException(status_code=404, detail="Gift recommendation not found.")

    selection = database.scalar(
        select(GiftSelection)
        .where(GiftSelection.session_id == session_id)
        .order_by(GiftSelection.id.desc())
        .limit(1)
    )
    if selection is None:
        selection = GiftSelection(
            session_id=session_id,
            selected_gift_id=suggestion.id,
        )
        database.add(selection)
    elif selection.selected_gift_id != suggestion.id:
        selection.selected_gift_id = suggestion.id
        selection.selected_at = datetime.now(timezone.utc)

    database.commit()
    database.refresh(selection)
    return GiftSelectionResponse(
        id=selection.id,
        session_id=selection.session_id,
        selected_gift_id=selection.selected_gift_id,
        selected_gift_name=suggestion.gift_name,
        selected_at=selection.selected_at,
    )
