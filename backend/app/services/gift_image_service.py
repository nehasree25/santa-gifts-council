"""Generate product images for gift recommendations with Pollinations Classic."""

import asyncio
import logging
from collections.abc import Sequence
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlparse

import httpx

from app.core.config import settings
from app.schemas.recommendation import GiftRecommendation

logger = logging.getLogger(__name__)
POLLINATIONS_IMAGE_ENDPOINT = "https://image.pollinations.ai/prompt/"
POLLINATIONS_MIN_REQUEST_INTERVAL_SECONDS = 45
MAX_REQUEST_ATTEMPTS = 3
RETRY_DELAYS_SECONDS = (3, 6)
RETRYABLE_HTTP_STATUSES = frozenset({429, 502, 503, 504})


def build_gift_image_prompt(
    gift_name: str,
    description: str,
    gift_category: str | None = None,
    elf_type: str | None = None,
) -> str:
    """Create a specific text-to-image prompt, with a different look per elf."""
    category_description = (
        f"Gift category: {gift_category.strip()}. " if gift_category else ""
    )
    visual_styles = {
        "practical": "functional, tidy arrangement emphasizing useful details",
        "sentimental": "warm, thoughtful presentation with a personal keepsake feel",
        "chaotic": "playful, unexpected composition while keeping the gift clearly recognizable",
    }
    visual_style = visual_styles.get(elf_type or "", "refined product presentation")
    return (
        f"Photorealistic professional product photograph of {gift_name.strip()}. "
        f"{description.strip()} {category_description}"
        f"The gift is the single main subject, shown in a {visual_style}. "
        "Clean attractive background, studio lighting, high-quality composition, "
        "sharp realistic details. No text, watermark, logo, or unrelated objects."
    )


class GiftImageService:
    """Generates optional image URLs using the anonymous Pollinations API."""

    async def generate_images(
        self,
        recommendations: Sequence[GiftRecommendation],
    ) -> list[str | None]:
        """Generate one image per gift; provider failures degrade to null URLs."""
        if not settings.image_generation_enabled:
            logger.info("Pollinations image generation is disabled by configuration")
            return [None] * len(recommendations)

        image_urls: list[str | None] = []
        minimum_gap = max(
            settings.image_generation_delay,
            POLLINATIONS_MIN_REQUEST_INTERVAL_SECONDS,
        )
        for index, recommendation in enumerate(recommendations):
            if index:
                await asyncio.sleep(minimum_gap)
            image_urls.append(
                await self.generate_gift_image(
                    recommendation.gift_name,
                    recommendation.description,
                )
            )
        return image_urls

    async def generate_gift_image(
        self,
        gift_name: str,
        description: str,
    ) -> str | None:
        """Generate one image for a gift using the Pollinations Classic API."""
        return await generate_gift_image(gift_name, description)


async def generate_gift_image(gift_name: str, description: str) -> str | None:
    """Request and validate one image from Pollinations' anonymous API."""
    if not settings.image_generation_enabled:
        logger.info("Pollinations image generation skipped: disabled by configuration")
        return None

    prompt = build_gift_image_prompt(gift_name, description)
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
