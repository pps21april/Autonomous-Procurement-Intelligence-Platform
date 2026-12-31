"""Shared audited execution helper with timeouts, transient retries, and classification."""

import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import get_settings
from app.core.resilience import ErrorClass, classify_error, execute_with_retry_and_timeout
from app.schemas.analysis import ToolCallAudit


class ToolExecutionError(RuntimeError):
    """Raised when an audited tool fails after exhausting any allowed retries."""

    def __init__(
        self,
        message: str,
        *,
        error_class: ErrorClass,
        audit: ToolCallAudit,
    ) -> None:
        super().__init__(message)
        self.error_class = error_class
        self.audit = audit


async def run_audited_tool(
    *,
    node: str,
    tool_name: str,
    arguments: dict[str, Any],
    func: Callable[[], Awaitable[Any]],
    summarize: Callable[[Any], str],
    timeout_seconds: float | None = None,
    max_retries: int | None = None,
    base_backoff_seconds: float | None = None,
    max_backoff_seconds: float | None = None,
) -> tuple[Any, ToolCallAudit]:
    """Execute an async tool with timeout, transient exponential backoff, and audit output."""
    cfg = get_settings()
    resolved_timeout = (
        timeout_seconds if timeout_seconds is not None else cfg.tool_timeout_seconds
    )
    resolved_retries = max_retries if max_retries is not None else cfg.transient_max_retries
    resolved_base_backoff = (
        base_backoff_seconds
        if base_backoff_seconds is not None
        else cfg.retry_base_backoff_seconds
    )
    resolved_max_backoff = (
        max_backoff_seconds
        if max_backoff_seconds is not None
        else cfg.retry_max_backoff_seconds
    )

    start = time.perf_counter()
    attempts_attempted = 0

    async def _wrapped() -> Any:
        nonlocal attempts_attempted
        attempts_attempted += 1
        return await func()

    try:
        result, attempts = await execute_with_retry_and_timeout(
            _wrapped,
            operation_name=f"{node}.{tool_name}",
            timeout_seconds=resolved_timeout,
            max_retries=resolved_retries,
            base_backoff_seconds=resolved_base_backoff,
            max_backoff_seconds=resolved_max_backoff,
        )
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        audit = ToolCallAudit(
            node=node,
            tool_name=tool_name,
            arguments=arguments,
            status="success",
            duration_ms=duration_ms,
            summary=summarize(result),
            attempt=attempts,
        )
        return result, audit
    except Exception as exc:
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        err_class = classify_error(exc)
        audit = ToolCallAudit(
            node=node,
            tool_name=tool_name,
            arguments=arguments,
            status="error",
            duration_ms=duration_ms,
            summary=f"{tool_name} failed ({err_class})",
            error=str(exc),
            attempt=max(1, attempts_attempted),
            error_class=err_class,
        )
        raise ToolExecutionError(
            f"Tool '{tool_name}' failed: {exc}",
            error_class=err_class,
            audit=audit,
        ) from exc
