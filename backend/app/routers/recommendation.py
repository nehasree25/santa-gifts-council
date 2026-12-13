"""API endpoint that creates a session and saves three elf recommendations."""

import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.models.gift_session import GiftSession
from app.models.gift_suggestion import GiftSuggestion
from app.schemas.recommendation import (
    RecommendationRequest,
    RecommendationResponse,
)
from app.services.elf_service import (
    ElfService,
    RecommendationGenerationError,
    elf_service,
)
from app.services.groq_service import (
    GroqAuthenticationError,
    GroqModelUnavailableError,
    GroqNotConfiguredError,
    GroqRateLimitError,
    GroqRequestRejectedError,
    GroqServiceError,
    GroqTimeoutError,
)
from app.services.gift_image_service import GiftImageService, gift_image_service

router = APIRouter(prefix="/api/gifts", tags=["gift recommendations"])


def get_elf_service() -> ElfService:
    """Provide the shared elf service; replaceable in tests."""
    return elf_service


def get_gift_image_service() -> GiftImageService:
    """Provide the shared image service; replaceable in tests."""
    return gift_image_service


@router.post(
    "/recommend/",
    response_model=RecommendationResponse,
    status_code=201,
    responses={
        502: {"description": "Groq request or recommendation generation failed."},
        503: {"description": "Groq is not configured or is rate-limiting requests."},
    },
)
async def recommend_gifts(
    request: RecommendationRequest,
    database: Session = Depends(get_db),
    elves: ElfService = Depends(get_elf_service),
    images: GiftImageService = Depends(get_gift_image_service),
) -> RecommendationResponse:
    """Generate, validate, and save one recommendation from each elf."""
    try:
        recommendations = await elves.generate_recommendations(request)
    except GroqNotConfiguredError:
        raise HTTPException(
            status_code=503,
            detail="Groq is not configured. Set GROQ_API_KEY in the backend environment.",
        ) from None
    except GroqRateLimitError:
        raise HTTPException(
            status_code=503,
            detail="Groq is temporarily rate-limiting requests. Please try again later.",
        ) from None
    except GroqAuthenticationError:
        raise HTTPException(
            status_code=502,
            detail="Groq rejected the backend API key. Verify GROQ_API_KEY.",
        ) from None
    except GroqModelUnavailableError:
        raise HTTPException(
            status_code=502,
            detail=(
                "The configured Groq model is unavailable to this account. "
                "Verify GROQ_MODEL and account access."
            ),
        ) from None
    except GroqRequestRejectedError:
        raise HTTPException(
            status_code=502,
            detail="Groq rejected the request. Verify the configured model and request options.",
        ) from None
    except GroqTimeoutError:
        raise HTTPException(
            status_code=504,
            detail="Groq did not respond in time. Please try again.",
        ) from None
    except (GroqServiceError, RecommendationGenerationError):
        raise HTTPException(
            status_code=502,
            detail="Gift recommendations could not be generated. Please try again.",
        ) from None

    image_urls = await images.generate_images(recommendations)
    recommendations = [
        recommendation.model_copy(update={"image_url": image_url})
        for recommendation, image_url in zip(recommendations, image_urls, strict=True)
    ]

    session = GiftSession(
        browser_session_id=request.browser_session_id or str(uuid4()),
        recipient_name=request.recipient_name,
        relationship=request.relationship,
        recipient_interests=json.dumps(
            request.recipient_interests,
            ensure_ascii=False,
        ),
        budget=request.budget,
        currency=request.currency,
        occasion=request.occasion,
        additional_preferences=request.additional_preferences,
    )
    try:
        database.add(session)
        database.flush()
        database.add_all(
            [
                GiftSuggestion(
                    session_id=session.id,
                    elf_type=recommendation.elf_type,
                    gift_name=recommendation.gift_name,
                    description=recommendation.description,
                    estimated_price=recommendation.estimated_price,
                    reasoning=recommendation.reasoning,
                    image_url=recommendation.image_url,
                )
                for recommendation in recommendations
            ]
        )
        database.commit()
    except SQLAlchemyError:
        database.rollback()
        raise

    return RecommendationResponse(
        session_id=session.id,
        recipient_name=session.recipient_name,
        recommendations=recommendations,
    )
