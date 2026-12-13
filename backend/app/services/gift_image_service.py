"""Generate product images for gift recommendations with Pollinations Classic."""

import asyncio
import hashlib
import json
import logging
import threading
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import SessionLocal
from app.models.gift_image_cache import GiftImageCache
from app.schemas.recommendation import GiftRecommendation

logger = logging.getLogger(__name__)
POLLINATIONS_IMAGE_ENDPOINT = "https://image.pollinations.ai/prompt/"
POLLINATIONS_MIN_REQUEST_INTERVAL_SECONDS = 45
MAX_REQUEST_ATTEMPTS = 3
RETRY_DELAYS_SECONDS = (3, 6)
RETRYABLE_HTTP_STATUSES = frozenset({429, 502, 503, 504})
_CACHE_LOCKS_GUARD = threading.Lock()
_CACHE_LOCKS: dict[str, tuple[asyncio.Lock, int]] = {}


def build_gift_image_prompt(
    gift_name: str,
    description: str,
    recipient_interests: Sequence[str] = (),
    elf_type: str | None = None,
) -> str:
    """Create a realistic product-photo prompt grounded in the recommendation."""
    visual_styles = {
        "practical": (
            "a useful, orderly professional presentation emphasizing functional "
            "details"
        ),
        "sentimental": (
            "a warm, thoughtful, premium presentation with a personal keepsake feel"
        ),
        "chaotic": (
            "a creative, surprising composition while keeping the gift clearly "
            "recognizable"
        ),
    }
    visual_style = visual_styles.get(elf_type or "", "refined commercial presentation")
    interests = ", ".join(
        interest.strip()
        for interest in recipient_interests
        if interest.strip()
    )
    interest_context = (
        f"Recipient interests for subtle context: {interests}. "
        "Do not add products unrelated to the described gift. "
        if interests
        else ""
    )
    return (
        "Create an ultra-realistic, premium commercial product photograph of "
        f"{gift_name.strip()}. Faithfully represent this exact gift: "
        f"{description.strip()} "
        f"{interest_context}"
        "Show the complete gift as the single primary subject, with accurate "
        "product shape and proportions, realistic materials and textures, fine "
        "surface details, natural shadows and reflections, soft professional "
        "studio lighting, balanced composition, and sharp focus. "
        f"Use a {visual_style}. "
        "Keep a clean, elegant background with only a subtle Christmas atmosphere: "
        "soft warm fairy lights, restrained red and gold accents, or a small pine "
        "detail. Keep decorations secondary and do not invent accessories not "
        "included in the gift description. The result must look like a real camera "
        "photograph, not a cartoon, anime, illustration, or 3D render. "
        "Avoid distorted proportions, multiple unrelated products, readable text, "
        "fake brand logos, and watermarks. If personalization is relevant, suggest "
        "it visually without legible text."
    )


def build_gift_image_cache_key(gift_name: str, description: str) -> str:
    """Hash normalized gift details so only exact normalized matches are reused."""
    normalized_name = gift_name.strip().lower()
    normalized_description = description.strip().lower()
    identity = json.dumps(
        [normalized_name, normalized_description],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def get_cached_gift_image(
    gift_name: str,
    description: str,
    database: Session | None = None,
) -> str | None:
    """Return a valid cached image URL for the exact normalized gift details."""
    cache_key = build_gift_image_cache_key(gift_name, description)
    if database is not None:
        cache_entry = database.scalar(
            select(GiftImageCache).where(GiftImageCache.cache_key == cache_key)
        )
        return (
            _validate_image_url(cache_entry.image_url)
            if cache_entry is not None
            else None
        )

    with SessionLocal() as cache_database:
        cache_entry = cache_database.scalar(
            select(GiftImageCache).where(GiftImageCache.cache_key == cache_key)
        )
        return (
            _validate_image_url(cache_entry.image_url)
            if cache_entry is not None
            else None
        )


def _store_cached_gift_image(
    database: Session,
    gift_name: str,
    description: str,
    image_url: str,
) -> str:
    normalized_name = gift_name.strip().lower()
    normalized_description = description.strip().lower()
    cache_key = build_gift_image_cache_key(gift_name, description)
    existing = database.scalar(
        select(GiftImageCache).where(GiftImageCache.cache_key == cache_key)
    )
    if existing is not None and _validate_image_url(existing.image_url):
        return existing.image_url

    if existing is None:
        database.add(
            GiftImageCache(
                cache_key=cache_key,
                normalized_gift_name=normalized_name,
                normalized_description=normalized_description,
                image_url=image_url,
            )
        )
    else:
        existing.normalized_gift_name = normalized_name
        existing.normalized_description = normalized_description
        existing.image_url = image_url

    try:
        database.commit()
    except IntegrityError:
        database.rollback()
        cached_image = get_cached_gift_image(
            gift_name,
            description,
            database,
        )
        if cached_image is not None:
            return cached_image
        raise
    return image_url


@asynccontextmanager
async def _cache_key_lock(cache_key: str) -> AsyncGenerator[None, None]:
    with _CACHE_LOCKS_GUARD:
        lock_record = _CACHE_LOCKS.get(cache_key)
        if lock_record is None:
            lock, active_users = asyncio.Lock(), 0
        else:
            lock, active_users = lock_record
        _CACHE_LOCKS[cache_key] = (lock, active_users + 1)

    try:
        async with lock:
            yield
    finally:
        with _CACHE_LOCKS_GUARD:
            lock, active_users = _CACHE_LOCKS[cache_key]
            if active_users == 1:
                del _CACHE_LOCKS[cache_key]
            else:
                _CACHE_LOCKS[cache_key] = (lock, active_users - 1)


class GiftImageService:
    """Generates optional image URLs using the anonymous Pollinations API."""

    async def generate_images(
        self,
        recommendations: Sequence[GiftRecommendation],
        database: Session | None = None,
    ) -> list[str | None]:
        """Generate one image per gift; provider failures degrade to null URLs."""
        if not settings.image_generation_enabled:
            logger.info("Pollinations image generation is disabled by configuration")
            return [None] * len(recommendations)

        image_urls: list[str | None] = []
        has_requested_image = False
        minimum_gap = max(
            settings.image_generation_delay,
            POLLINATIONS_MIN_REQUEST_INTERVAL_SECONDS,
        )
        for recommendation in recommendations:
            cached_image = self._get_cached_image(
                recommendation.gift_name,
                recommendation.description,
                database,
            )
            if cached_image is not None:
                image_urls.append(cached_image)
                continue

            if has_requested_image:
                await asyncio.sleep(minimum_gap)
            image_urls.append(
                await self.generate_gift_image(
                    recommendation.gift_name,
                    recommendation.description,
                    recommendation.matched_interests,
                    recommendation.elf_type,
                    database,
                )
            )
            has_requested_image = True
        return image_urls

    @staticmethod
    def _get_cached_image(
        gift_name: str,
        description: str,
        database: Session | None,
    ) -> str | None:
        try:
            cached_image = get_cached_gift_image(
                gift_name,
                description,
                database,
            )
        except SQLAlchemyError as error:
            if database is not None:
                database.rollback()
            logger.warning(
                "Pollinations image-cache lookup failed (%s)",
                type(error).__name__,
            )
            return None
        if database is not None and database.in_transaction():
            database.rollback()
        return cached_image

    async def generate_gift_image(
        self,
        gift_name: str,
        description: str,
        recipient_interests: Sequence[str] = (),
        elf_type: str | None = None,
        database: Session | None = None,
    ) -> str | None:
        """Generate one image for a gift using the Pollinations Classic API."""
        return await generate_gift_image(
            gift_name,
            description,
            recipient_interests,
            elf_type,
            database,
        )


async def generate_gift_image(
    gift_name: str,
    description: str,
    recipient_interests: Sequence[str] = (),
    elf_type: str | None = None,
    database: Session | None = None,
) -> str | None:
    """Request and validate one image from Pollinations' anonymous API."""
    if not settings.image_generation_enabled:
        logger.info("Pollinations image generation skipped: disabled by configuration")
        return None

    if database is None:
        with SessionLocal() as cache_database:
            return await _generate_gift_image_with_cache(
                gift_name,
                description,
                recipient_interests,
                elf_type,
                cache_database,
            )
    return await _generate_gift_image_with_cache(
        gift_name,
        description,
        recipient_interests,
        elf_type,
        database,
    )


async def _generate_gift_image_with_cache(
    gift_name: str,
    description: str,
    recipient_interests: Sequence[str],
    elf_type: str | None,
    database: Session,
) -> str | None:
    cache_key = build_gift_image_cache_key(gift_name, description)
    async with _cache_key_lock(cache_key):
        try:
            cached_image = get_cached_gift_image(
                gift_name,
                description,
                database,
            )
        except SQLAlchemyError as error:
            database.rollback()
            logger.warning(
                "Pollinations image-cache lookup failed (%s)",
                type(error).__name__,
            )
            cached_image = None
        else:
            if database.in_transaction():
                database.rollback()
        if cached_image is not None:
            logger.info("Reusing cached Pollinations image for gift")
            return cached_image

        image_url = await _request_gift_image(
            gift_name,
            description,
            recipient_interests,
            elf_type,
        )
        if image_url is None:
            return None

        try:
            return _store_cached_gift_image(
                database,
                gift_name,
                description,
                image_url,
            )
        except SQLAlchemyError as error:
            database.rollback()
            logger.warning(
                "Pollinations image succeeded but cache storage failed (%s)",
                type(error).__name__,
            )
            return image_url


async def _request_gift_image(
    gift_name: str,
    description: str,
    recipient_interests: Sequence[str],
    elf_type: str | None,
) -> str | None:
    prompt = build_gift_image_prompt(
        gift_name,
        description,
        recipient_interests,
        elf_type,
    )
    encoded_prompt = quote(prompt, safe="")
    image_endpoint = f"{POLLINATIONS_IMAGE_ENDPOINT}{encoded_prompt}"
    logger.info("Starting Pollinations image generation")

    try:
        async with httpx.AsyncClient(
            timeout=max(settings.image_request_timeout, 1),
            follow_redirects=True,
        ) as client:
            for attempt in range(MAX_REQUEST_ATTEMPTS):
                try:
                    response = await client.get(
                        image_endpoint,
                        params={"width": 768, "height": 768},
                    )
                except httpx.TimeoutException:
                    if await _retry_temporary_failure(
                        attempt,
                        "request timed out",
                    ):
                        continue
                    return None
                except httpx.RequestError as error:
                    if await _retry_temporary_failure(
                        attempt,
                        f"connection/request error ({type(error).__name__})",
                    ):
                        continue
                    return None

                retry_after = _parse_retry_after(
                    response.headers.get("Retry-After")
                )
                if response.status_code == 402:
                    if retry_after is None:
                        logger.warning(
                            "Pollinations returned HTTP 402 without Retry-After; "
                            "skipping image generation"
                        )
                        return None
                    if await _retry_temporary_failure(
                        attempt,
                        "rate limit (HTTP 402)",
                        retry_after,
                    ):
                        continue
                    return None

                if response.status_code in RETRYABLE_HTTP_STATUSES:
                    if await _retry_temporary_failure(
                        attempt,
                        f"temporary HTTP {response.status_code}",
                        retry_after,
                    ):
                        continue
                    return None

                if not 200 <= response.status_code < 300:
                    logger.warning(
                        "Pollinations image generation failed with HTTP %s",
                        response.status_code,
                    )
                    return None

                content_type = response.headers.get("Content-Type", "")
                if (
                    not content_type.lower().startswith("image/")
                    or not response.content
                ):
                    logger.warning(
                        "Pollinations returned an empty or non-image response "
                        "(content_type=%s)",
                        content_type or "missing",
                    )
                    return None

                image_url = _validate_image_url(str(response.url))
                logger.info(
                    "Pollinations image generation succeeded; "
                    "valid_image_url_extracted=%s",
                    image_url is not None,
                )
                if image_url is None:
                    logger.warning(
                        "Pollinations response did not contain a valid image URL"
                    )
                return image_url
    except Exception as error:
        logger.warning(
            "Pollinations image generation failed unexpectedly (%s)",
            type(error).__name__,
        )
    return None


async def _retry_temporary_failure(
    attempt: int,
    reason: str,
    retry_after: float | None = None,
) -> bool:
    """Wait before a bounded retry for one temporary image request failure."""
    if attempt >= MAX_REQUEST_ATTEMPTS - 1:
        logger.warning(
            "Pollinations image generation failed after %s attempts (%s)",
            MAX_REQUEST_ATTEMPTS,
            reason,
        )
        return False

    retry_delay = RETRY_DELAYS_SECONDS[attempt]
    if retry_after is not None:
        retry_delay = max(retry_delay, retry_after)

    max_retry_delay = max(settings.image_rate_limit_max_retry_delay, 0)
    if retry_delay > max_retry_delay:
        logger.warning(
            "Pollinations retry wait %.1fs exceeds the configured cap; "
            "skipping image generation (%s)",
            retry_delay,
            reason,
        )
        return False

    logger.warning(
        "Pollinations temporary failure (%s); retrying attempt %s/%s "
        "after %.1f seconds",
        reason,
        attempt + 2,
        MAX_REQUEST_ATTEMPTS,
        retry_delay,
    )
    await asyncio.sleep(retry_delay)
    return True


def _parse_retry_after(value: str | None) -> float | None:
    """Parse Retry-After as seconds or an HTTP date."""
    if not value:
        return None
    try:
        return max(float(value), 0)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max((retry_at - datetime.now(timezone.utc)).total_seconds(), 0)


def _validate_image_url(candidate: str) -> str | None:
    """Return a normalized public HTTP(S) URL only when it has a valid host."""
    normalized_url = candidate.strip()
    if not normalized_url or any(character.isspace() for character in normalized_url):
        return None
    try:
        parsed_url = urlparse(normalized_url)
        if (
            parsed_url.scheme.lower() not in ("http", "https")
            or not parsed_url.hostname
            or parsed_url.username is not None
            or parsed_url.password is not None
        ):
            return None
        parsed_url.port
    except ValueError:
        return None
    return normalized_url


gift_image_service = GiftImageService()
