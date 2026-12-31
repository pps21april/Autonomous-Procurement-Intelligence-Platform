"""LLM protocol and Gemini adapter for Day 3+ agent reasoning nodes."""

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from fastapi import Depends

from app.core.config import Settings, get_settings
from app.core.resilience import ErrorClass, classify_error, execute_with_retry_and_timeout
from app.schemas.analysis import (
    EvaluationNarrative,
    IntentClassification,
    NegotiationPackageLLM,
    ReviewLLMOutput,
)

logger = logging.getLogger(__name__)

_INTENT_SYSTEM_PROMPT = """You are the Supervisor Orchestrator for an enterprise procurement AI.
Classify the user's request intent into one of two categories:
- `compare_only`: user wants quotation extraction, comparison, scoring, or recommendation only.
- `compare_and_negotiate`: user also wants negotiation strategy, counter-offer terms, or a
  vendor negotiation email drafted.

Set `negotiation_requested=true` iff `intent == "compare_and_negotiate"`.
Keep `reasoning` concise (1 sentence).
"""

_NARRATIVE_SYSTEM_PROMPT = """You are a senior enterprise procurement analyst preparing an
executive recommendation summary.

STRICT GROUNDING RULES:
1. Use ONLY the numbers, vendor codes, PO numbers, policy rules, and facts in the JSON input.
2. NEVER invent historical performance, prices, delivery days, warranties, or certifications.
3. Explicitly note disqualified/inactive vendors, missing historical data, or `needs_review`
   flags if present.
4. Do NOT alter the deterministic winner (`recommended_vendor_code`) or any calculated score.
5. Cite relevant policy documents (e.g., `approval_thresholds.md`, `vendor_compliance_sla.md`,
   `negotiation_guidelines.md`) and PO numbers in `cited_evidence` when present.
"""

_NEGOTIATION_SYSTEM_PROMPT = """You are an enterprise procurement negotiation strategist preparing
a commercial negotiation strategy and a DRAFT outbound vendor email for human manager review.

STRICT POLICY & CONFIDENTIALITY RULES (negotiation_guidelines.md):
1. Use ONLY the deterministic `targets`, `vendor_history`, and `policy_snippets` provided.
2. NEVER invent PO numbers, past discounts, prices, warranties, or delivery metrics.
3. In `email_subject` and `email_body`:
   - NEVER mention any competing vendor's name, code, filename, or exact competing price.
   - Refer only to generalized market benchmarks or internal target pricing.
   - NEVER claim the email has been sent or that a PO has been issued automatically.
4. If `manager_feedback` is provided, directly address every requested modification while still
   respecting all confidentiality rules.
5. If `reviewer_feedback` is provided (from an automatic policy retry), fix EVERY cited issue.
"""

_REVIEW_SYSTEM_PROMPT = """You are a procurement quality & compliance reviewer auditing a
recommendation and optional negotiation email before human manager approval.

CHECK FOR:
1. Subtle tone issues, unsupported qualitative claims, or missing caveats.
2. Alignment between the recommendation narrative, deterministic targets, and policy rules.
3. Whether any manager feedback was properly addressed.
Be concise and objective. Do NOT invent missing facts or alter scores.
"""


class AnalysisLLMError(RuntimeError):
    """Raised when an agent LLM call fails or is unconfigured."""

    def __init__(self, message: str, *, code: str = "AGENT_LLM_ERROR") -> None:
        super().__init__(message)
        self.code = code


async def call_llm_with_retry[T](
    func: Callable[[], Awaitable[T]],
    *,
    operation_name: str,
) -> tuple[T, int]:
    """Run a qualitative LLM call with timeout and transient backoff using app settings."""
    cfg = get_settings()
    return await execute_with_retry_and_timeout(
        func,
        operation_name=operation_name,
        timeout_seconds=cfg.gemini_timeout_seconds,
        max_retries=cfg.transient_max_retries,
        base_backoff_seconds=cfg.retry_base_backoff_seconds,
        max_backoff_seconds=cfg.retry_max_backoff_seconds,
        error_code_getter=lambda exc: getattr(exc, "code", None),
    )


def classify_llm_error(exc: AnalysisLLMError) -> ErrorClass:
    return classify_error(exc, code=exc.code)


class AnalysisLLM(Protocol):
    """Protocol abstracting structured agent LLM calls for offline testability."""

    @property
    def model_name(self) -> str: ...

    async def classify_intent(self, *, user_query: str) -> IntentClassification: ...

    async def generate_evaluation_narrative(
        self, *, context: dict[str, Any]
    ) -> EvaluationNarrative: ...

    async def generate_negotiation_package(
        self, *, context: dict[str, Any]
    ) -> NegotiationPackageLLM: ...

    async def review_recommendation(
        self, *, context: dict[str, Any]
    ) -> ReviewLLMOutput: ...


class LangChainGeminiAnalysisLLM:
    """Gemini structured-output adapter built on langchain-google-genai."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str = "gemini-3.5-flash-lite",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._llm: Any | None = None

    @property
    def model_name(self) -> str:
        return self._model

    def _get_llm(self) -> Any:
        if not self._api_key or self._api_key.startswith("your_"):
            raise AnalysisLLMError(
                "GEMINI_API_KEY is not configured for agent reasoning.",
                code="LLM_NOT_CONFIGURED",
            )
        if self._llm is None:
            from langchain_google_genai import ChatGoogleGenerativeAI

            self._llm = ChatGoogleGenerativeAI(
                model=self._model,
                google_api_key=self._api_key,
                timeout=self._timeout_seconds,
                max_retries=self._max_retries,
            )
        return self._llm

    async def classify_intent(self, *, user_query: str) -> IntentClassification:
        from langchain_core.messages import HumanMessage, SystemMessage

        runnable = self._get_llm().with_structured_output(IntentClassification)
        messages = [
            SystemMessage(content=_INTENT_SYSTEM_PROMPT),
            HumanMessage(content=f"User procurement request:\n{user_query}"),
        ]
        try:
            result = await runnable.ainvoke(messages)
        except AnalysisLLMError:
            raise
        except Exception as exc:
            raise AnalysisLLMError(
                f"Intent classification failed: {exc}",
                code="LLM_INTENT_ERROR",
            ) from exc

        if isinstance(result, IntentClassification):
            return result.model_copy(update={"source": "llm"})
        if isinstance(result, dict):
            parsed = IntentClassification.model_validate(result)
            return parsed.model_copy(update={"source": "llm"})
        raise AnalysisLLMError(
            f"Unexpected intent classification output type: {type(result).__name__}",
            code="LLM_INVALID_OUTPUT",
        )

    async def generate_evaluation_narrative(
        self, *, context: dict[str, Any]
    ) -> EvaluationNarrative:
        from langchain_core.messages import HumanMessage, SystemMessage

        runnable = self._get_llm().with_structured_output(EvaluationNarrative)
        messages = [
            SystemMessage(content=_NARRATIVE_SYSTEM_PROMPT),
            HumanMessage(
                content=(
                    "Prepare a grounded executive recommendation JSON from the following "
                    "deterministic evaluation evidence:\n\n"
                    f"{json.dumps(context, indent=2, default=str)}"
                )
            ),
        ]
        try:
            result = await runnable.ainvoke(messages)
        except AnalysisLLMError:
            raise
        except Exception as exc:
            raise AnalysisLLMError(
                f"Evaluation narrative generation failed: {exc}",
                code="LLM_NARRATIVE_ERROR",
            ) from exc

        if isinstance(result, EvaluationNarrative):
            return result
        if isinstance(result, dict):
            return EvaluationNarrative.model_validate(result)
        raise AnalysisLLMError(
            f"Unexpected evaluation narrative output type: {type(result).__name__}",
            code="LLM_INVALID_OUTPUT",
        )

    async def generate_negotiation_package(
        self, *, context: dict[str, Any]
    ) -> NegotiationPackageLLM:
        from langchain_core.messages import HumanMessage, SystemMessage

        runnable = self._get_llm().with_structured_output(NegotiationPackageLLM)
        messages = [
            SystemMessage(content=_NEGOTIATION_SYSTEM_PROMPT),
            HumanMessage(
                content=(
                    "Prepare a grounded negotiation strategy and DRAFT vendor email JSON from "
                    "the following context (respecting all confidentiality rules):\n\n"
                    f"{json.dumps(context, indent=2, default=str)}"
                )
            ),
        ]
        try:
            result = await runnable.ainvoke(messages)
        except AnalysisLLMError:
            raise
        except Exception as exc:
            raise AnalysisLLMError(
                f"Negotiation package generation failed: {exc}",
                code="LLM_NEGOTIATION_ERROR",
            ) from exc

        if isinstance(result, NegotiationPackageLLM):
            return result
        if isinstance(result, dict):
            return NegotiationPackageLLM.model_validate(result)
        raise AnalysisLLMError(
            f"Unexpected negotiation output type: {type(result).__name__}",
            code="LLM_INVALID_OUTPUT",
        )

    async def review_recommendation(
        self, *, context: dict[str, Any]
    ) -> ReviewLLMOutput:
        from langchain_core.messages import HumanMessage, SystemMessage

        runnable = self._get_llm().with_structured_output(ReviewLLMOutput)
        messages = [
            SystemMessage(content=_REVIEW_SYSTEM_PROMPT),
            HumanMessage(
                content=(
                    "Perform a concise qualitative quality & grounding review of this "
                    "procurement package:\n\n"
                    f"{json.dumps(context, indent=2, default=str)}"
                )
            ),
        ]
        try:
            result = await runnable.ainvoke(messages)
        except AnalysisLLMError:
            raise
        except Exception as exc:
            raise AnalysisLLMError(
                f"Qualitative review failed: {exc}",
                code="LLM_REVIEW_ERROR",
            ) from exc

        if isinstance(result, ReviewLLMOutput):
            return result
        if isinstance(result, dict):
            return ReviewLLMOutput.model_validate(result)
        raise AnalysisLLMError(
            f"Unexpected review output type: {type(result).__name__}",
            code="LLM_INVALID_OUTPUT",
        )


def build_analysis_llm(settings: Settings | None = None) -> AnalysisLLM:
    cfg = settings or get_settings()
    return LangChainGeminiAnalysisLLM(
        api_key=cfg.gemini_api_key,
        model=cfg.gemini_model,
        timeout_seconds=cfg.gemini_timeout_seconds,
        max_retries=cfg.gemini_max_retries,
    )


def get_analysis_llm(settings: Settings = Depends(get_settings)) -> AnalysisLLM:
    return build_analysis_llm(settings)
