"""LangSmith observability & LangGraph run-config enrichment helpers.

Tracing stays strictly opt-in via standard LangSmith environment variables
(`LANGCHAIN_TRACING_V2=true` or `LANGSMITH_TRACING=true`, plus `LANGSMITH_API_KEY`
or `LANGCHAIN_API_KEY`). This module never logs or exposes API keys.
"""

import os
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings, get_settings


@dataclass(frozen=True)
class LangSmithStatus:
    """Safe, secret-free snapshot of LangSmith tracing configuration."""

    enabled: bool
    api_key_configured: bool
    project: str
    endpoint: str
    ready_to_trace: bool
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "api_key_configured": self.api_key_configured,
            "project": self.project,
            "endpoint": self.endpoint,
            "ready_to_trace": self.ready_to_trace,
            "warnings": list(self.warnings),
        }


def _is_truthy(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


def _is_real_key(raw: str | None) -> bool:
    if not raw:
        return False
    cleaned = raw.strip()
    return bool(cleaned) and not cleaned.startswith("your_")


def get_langsmith_status(env: dict[str, str] | None = None) -> LangSmithStatus:
    """Inspect environment variables to report LangSmith readiness safely."""
    source = env if env is not None else os.environ
    enabled = _is_truthy(source.get("LANGCHAIN_TRACING_V2")) or _is_truthy(
        source.get("LANGSMITH_TRACING")
    )
    api_key_configured = _is_real_key(source.get("LANGSMITH_API_KEY")) or _is_real_key(
        source.get("LANGCHAIN_API_KEY")
    )
    project = (
        source.get("LANGSMITH_PROJECT")
        or source.get("LANGCHAIN_PROJECT")
        or "procure-ai"
    ).strip()
    endpoint = (
        source.get("LANGSMITH_ENDPOINT")
        or source.get("LANGCHAIN_ENDPOINT")
        or "https://api.smith.langchain.com"
    ).strip()

    warnings: list[str] = []
    if enabled and not api_key_configured:
        warnings.append(
            "LangSmith tracing flag is enabled, but LANGSMITH_API_KEY (or LANGCHAIN_API_KEY) "
            "is missing or still a placeholder."
        )
    if api_key_configured and not enabled:
        warnings.append(
            "LANGSMITH_API_KEY is set, but LANGCHAIN_TRACING_V2=true is not enabled."
        )

    return LangSmithStatus(
        enabled=enabled,
        api_key_configured=api_key_configured,
        project=project,
        endpoint=endpoint,
        ready_to_trace=enabled and api_key_configured,
        warnings=tuple(warnings),
    )


def build_langgraph_run_config(
    *,
    run_id: str,
    phase: str = "analyze",
    request_id: str | None = None,
    intent: str | None = None,
    negotiation_requested: bool | None = None,
    extra_tags: list[str] | None = None,
    extra_metadata: dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Build a LangGraph `RunnableConfig` enriched with tags and metadata for LangSmith."""
    cfg = settings or get_settings()
    tags = [
        "procure-ai",
        f"env:{cfg.app_env}",
        f"phase:{phase}",
    ]
    if intent:
        tags.append(f"intent:{intent}")
    if negotiation_requested is not None:
        tags.append("negotiation:on" if negotiation_requested else "negotiation:off")
    if extra_tags:
        tags.extend(extra_tags)

    metadata: dict[str, Any] = {
        "run_id": run_id,
        "phase": phase,
        "app_env": cfg.app_env,
        "app_version": cfg.app_version,
        "model": cfg.gemini_model,
    }
    if request_id:
        metadata["request_id"] = request_id
    if intent:
        metadata["intent"] = intent
    if negotiation_requested is not None:
        metadata["negotiation_requested"] = negotiation_requested
    if extra_metadata:
        metadata.update(extra_metadata)

    return {
        "configurable": {"thread_id": run_id},
        "run_name": f"procure-ai:{phase}",
        "tags": list(dict.fromkeys(tags)),
        "metadata": metadata,
    }
