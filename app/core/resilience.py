"""Day 5 reliability helpers: error classification, timeouts, and exponential backoff."""

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from typing import Literal

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as SATimeoutError

logger = logging.getLogger(__name__)

ErrorClass = Literal["transient", "permanent", "degraded"]

_TRANSIENT_PATTERNS = re.compile(
    r"(timeout|timed out|deadline exceeded|429|rate limit|resource exhausted|"
    r"too many requests|quota|500|502|503|504|service unavailable|bad gateway|"
    r"temporarily unavailable|connection reset|connection refused|broken pipe|"
    r"overloaded|try again)",
    re.IGNORECASE,
)

_PERMANENT_CODES = frozenset(
    {
        "LLM_NOT_CONFIGURED",
        "LLM_INVALID_OUTPUT",
        "NO_QUOTATIONS_FOUND",
        "NO_USABLE_QUOTATIONS",
        "REQUEST_NOT_FOUND",
        "VALIDATION_ERROR",
        "NOT_FOUND",
        "FORBIDDEN",
        "UNAUTHORIZED",
        "NO_EXTRACTABLE_TEXT",
    }
)


def classify_error(exc: BaseException, *, code: str | None = None) -> ErrorClass:
    """Classify an exception as `transient` (retryable) or `permanent` (fail fast)."""
    if code and code in _PERMANENT_CODES:
        return "permanent"

    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError, OSError)):
        return "transient"
    if isinstance(exc, (OperationalError, SATimeoutError)):
        return "transient"
    if isinstance(exc, DBAPIError) and getattr(exc, "connection_invalidated", False):
        return "transient"

    if isinstance(exc, (ValueError, TypeError, KeyError, PermissionError)):
        return "permanent"

    exc_code = getattr(exc, "code", None)
    if isinstance(exc_code, str) and exc_code in _PERMANENT_CODES:
        return "permanent"

    if _TRANSIENT_PATTERNS.search(str(exc)):
        return "transient"

    return "permanent"


def compute_backoff_seconds(
    *,
    attempt: int,
    base_seconds: float,
    max_seconds: float,
    jitter: bool = True,
) -> float:
    """Exponential backoff delay for 1-indexed failed attempt."""
    if base_seconds <= 0 or max_seconds <= 0:
        return 0.0
    delay = min(max_seconds, base_seconds * (2 ** max(0, attempt - 1)))
    if jitter:
        # Full-range bounded jitter (50%..100%) to prevent thundering herds.
        delay *= random.uniform(0.5, 1.0)
    return round(delay, 4)


async def execute_with_retry_and_timeout[T](
    func: Callable[[], Awaitable[T]],
    *,
    operation_name: str,
    timeout_seconds: float,
    max_retries: int = 2,
    base_backoff_seconds: float = 0.5,
    max_backoff_seconds: float = 8.0,
    error_code_getter: Callable[[BaseException], str | None] | None = None,
) -> tuple[T, int]:
    """Run an async operation with per-attempt timeout and transient exponential backoff.

    Returns `(result, attempts_used)`. Raises the last exception on permanent errors
    or once transient retries are exhausted.
    """
    max_attempts = max(1, 1 + max_retries)
    for attempt in range(1, max_attempts + 1):
        try:
            result = await asyncio.wait_for(func(), timeout=timeout_seconds)
            return result, attempt
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            code = error_code_getter(exc) if error_code_getter else getattr(exc, "code", None)
            err_class = classify_error(exc, code=code)
            is_last = attempt >= max_attempts

            if err_class != "transient" or is_last:
                logger.warning(
                    "operation_failed",
                    extra={
                        "operation": operation_name,
                        "attempt": attempt,
                        "max_attempts": max_attempts,
                        "error_class": err_class,
                        "error": str(exc),
                    },
                )
                raise

            delay = compute_backoff_seconds(
                attempt=attempt,
                base_seconds=base_backoff_seconds,
                max_seconds=max_backoff_seconds,
            )
            logger.warning(
                "operation_transient_retry",
                extra={
                    "operation": operation_name,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "delay_seconds": delay,
                    "error": str(exc),
                },
            )
            if delay > 0:
                await asyncio.sleep(delay)

    raise RuntimeError(f"Unexpected retry exit for {operation_name}")
