"""Day 7 tests for LangSmith observability helper and evaluation benchmark."""

import json

from app.core.config import Settings
from app.core.observability import build_langgraph_run_config, get_langsmith_status
from app.schemas.analysis import ScoringWeights
from app.services.eval_service import (
    DEFAULT_SCENARIOS_PATH,
    run_evaluation_benchmark,
    verify_sample_document_parsing,
)


def test_langsmith_status_states_without_exposing_secrets() -> None:
    off = get_langsmith_status({})
    assert off.enabled is False
    assert off.api_key_configured is False
    assert off.ready_to_trace is False
    assert off.warnings == ()

    partial_no_key = get_langsmith_status(
        {"LANGCHAIN_TRACING_V2": "true", "LANGSMITH_API_KEY": "your_langsmith_api_key_here"}
    )
    assert partial_no_key.enabled is True
    assert partial_no_key.api_key_configured is False
    assert partial_no_key.ready_to_trace is False
    assert len(partial_no_key.warnings) == 1

    partial_no_flag = get_langsmith_status({"LANGSMITH_API_KEY": "lsv2_secret_value"})
    assert partial_no_flag.enabled is False
    assert partial_no_flag.api_key_configured is True
    assert partial_no_flag.ready_to_trace is False
    assert "lsv2_secret_value" not in str(partial_no_flag.to_dict())

    ready = get_langsmith_status(
        {
            "LANGCHAIN_TRACING_V2": "true",
            "LANGSMITH_API_KEY": "lsv2_real_key_example",
            "LANGSMITH_PROJECT": "procure-ai-interview",
        }
    )
    assert ready.ready_to_trace is True
    assert ready.project == "procure-ai-interview"
    assert "lsv2_real_key_example" not in str(ready.to_dict())


def test_build_langgraph_run_config_enriches_tags_and_metadata() -> None:
    settings = Settings(app_env="test", gemini_model="gemini-test")
    cfg = build_langgraph_run_config(
        run_id="run-123",
        phase="analyze",
        request_id="req-456",
        intent="compare_and_negotiate",
        negotiation_requested=True,
        extra_tags=["interview-demo"],
        settings=settings,
    )
    assert cfg["configurable"] == {"thread_id": "run-123"}
    assert cfg["run_name"] == "procure-ai:analyze"
    assert "procure-ai" in cfg["tags"]
    assert "intent:compare_and_negotiate" in cfg["tags"]
    assert "negotiation:on" in cfg["tags"]
    assert "interview-demo" in cfg["tags"]
    assert cfg["metadata"]["run_id"] == "run-123"
    assert cfg["metadata"]["request_id"] == "req-456"
    assert cfg["metadata"]["model"] == "gemini-test"


def test_golden_scenarios_dataset_schema() -> None:
    raw = json.loads(DEFAULT_SCENARIOS_PATH.read_text(encoding="utf-8"))
    scenarios = raw["scenarios"]
    assert len(scenarios) >= 15
    ids = [s["id"] for s in scenarios]
    assert len(ids) == len(set(ids)), "Duplicate scenario IDs detected"
    for s in scenarios:
        # Validate scoring weights sum to 100.0 via production Pydantic schema.
        ScoringWeights.model_validate(s["weights"])
        assert s["user_query"].strip()
        assert len(s["quotations"]) >= 1


def test_sample_document_parsing_passes_all_three_formats() -> None:
    report = verify_sample_document_parsing()
    assert report.files_tested == 3
    assert report.files_passed == 3
    xlsx_entry = next(d for d in report.details if d["filename"].endswith(".xlsx"))
    assert xlsx_entry["formula_evaluations"] >= 1


async def test_offline_evaluation_benchmark_meets_quality_gates() -> None:
    payload = await run_evaluation_benchmark(mode="offline")
    m = payload["metrics"]
    assert m["total_scenarios"] == 18
    assert m["scenario_pass_rate_pct"] == 100.0
    assert m["sample_parse_success_pct"] == 100.0
    assert m["extraction_field_accuracy_pct"] == 100.0
    assert m["intent_routing_accuracy_pct"] == 100.0
    assert m["top1_winner_accuracy_pct"] == 100.0
    assert m["exact_ranking_accuracy_pct"] == 100.0
    assert m["policy_gate_accuracy_pct"] == 100.0
    assert m["tool_execution_success_pct"] == 100.0
    assert m["evidence_grounding_pct"] == 100.0
    assert m["confidentiality_compliance_pct"] == 100.0
    assert m["workflow_completion_pct"] == 100.0
    assert m["fault_recovery_pct"] == 100.0
