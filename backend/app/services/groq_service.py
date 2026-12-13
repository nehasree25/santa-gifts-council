"""Reusable asynchronous client for Groq chat completions."""

import json
import logging

from groq import (
    APIError,
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    AsyncGroq,
    BadRequestError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
)

from app.core.config import settings

logger = logging.getLogger(__name__)


class GroqServiceError(Exception):
    """A safe, user-facing description of a failed Groq request."""


class GroqNotConfiguredError(GroqServiceError):
    """Raised when no backend Groq API key has been configured."""


class GroqRateLimitError(GroqServiceError):
    """Raised when Groq rejects the request because of a rate limit."""


class GroqAuthenticationError(GroqServiceError):
    """Raised when Groq does not accept the configured API key."""


class GroqModelUnavailableError(GroqServiceError):
    """Raised when the configured model is not accessible to this account."""


class GroqRequestRejectedError(GroqServiceError):
    """Raised when Groq rejects the completion request parameters."""


class GroqTokenLimitError(GroqRequestRejectedError):
    """Raised when JSON generation exhausts its completion-token allowance."""


class GroqTimeoutError(GroqServiceError):
    """Raised when Groq does not respond before the request timeout."""


class GroqRequestError(GroqServiceError):
    """Raised for network, timeout, or provider-side failures."""


class GroqService:
    """Owns the SDK client and sends system/user chat-completion requests."""

    def __init__(self) -> None:
        self._client: AsyncGroq | None = None

    def _get_client(self) -> AsyncGroq:
        if not settings.groq_api_key.strip():
            raise GroqNotConfiguredError
        if self._client is None:
            self._client = AsyncGroq(
                api_key=settings.groq_api_key,
                timeout=30.0,
                max_retries=0,
            )
        return self._client

    async def complete_chat(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
    ) -> str:
        """Return JSON text from Groq without exposing provider error details."""
        try:
            client = self._get_client()
            completion = await client.chat.completions.create(
                model=settings.groq_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=temperature,
                max_completion_tokens=1200,
                response_format={"type": "json_object"},
            )
        except GroqNotConfiguredError:
            raise
        except APIStatusError as error:
            response_body = _log_api_status_error(error)
            if _is_token_limit_error(response_body):
                logger.error(
                    "Groq JSON generation reached max_completion_tokens"
                )
                raise GroqTokenLimitError from error
            if isinstance(error, RateLimitError):
                raise GroqRateLimitError from error
            if isinstance(error, AuthenticationError):
                raise GroqAuthenticationError from error
            if isinstance(error, (NotFoundError, PermissionDeniedError)):
                raise GroqModelUnavailableError from error
            if isinstance(error, BadRequestError):
                raise GroqRequestRejectedError from error
            raise GroqRequestError from error
        except APITimeoutError as error:
            logger.error("Groq request timed out (%s)", type(error).__name__)
            raise GroqTimeoutError from error
        except (APIConnectionError, APIError) as error:
            logger.error(
                "Groq request failed (%s)",
                type(error).__name__,
            )
            raise GroqRequestError from error

        if not completion.choices:
            logger.error("Groq returned no completion choices")
            raise GroqRequestError
        content = completion.choices[0].message.content
        if not isinstance(content, str) or not content.strip():
            logger.error("Groq returned an empty completion")
            raise GroqRequestError
        return content

    async def close(self) -> None:
        """Release the SDK's HTTP connection pool during application shutdown."""
        if self._client is not None:
            await self._client.close()
            self._client = None


groq_service = GroqService()


def _log_api_status_error(error: APIStatusError) -> object:
    """Log Groq's status and JSON error while redacting the configured key."""
    try:
        response_body = error.response.json()
    except ValueError:
        response_body = {"error": "Groq returned a non-JSON error response"}

    safe_message = _redact_api_key(str(error))
    safe_response_body = _redact_api_key(
        json.dumps(response_body, ensure_ascii=False, default=str)
    )
    logger.error(
        "Groq API error: status=%s error_type=%s message=%s response=%s",
        error.status_code,
        type(error).__name__,
        safe_message,
        safe_response_body,
    )
    return response_body


def _is_token_limit_error(response_body: object) -> bool:
    """Recognize Groq's JSON-generation failure caused by the output token cap."""
    response_text = json.dumps(
        response_body,
        ensure_ascii=False,
        default=str,
    ).casefold()
    return (
        "json_validate_failed" in response_text
        and "max completion tokens reached" in response_text
    )


def _redact_api_key(value: str) -> str:
    """Remove the configured key if a provider error ever echoes it."""
    api_key = settings.groq_api_key
    if api_key:
        return value.replace(api_key, "[REDACTED]")
    return value
