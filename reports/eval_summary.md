# ProcureAI Evaluation Benchmark Report

- **Mode:** `offline` (deterministic scenario adapters + real LangGraph, SQL, parsers, tools & HITL)
- **Dataset:** `data/eval/scenarios.json` (v1.0.0, 18 scenarios)
- **Executed at (UTC):** `2026-12-30T15:39:14.824671+00:00`
- **LangSmith tracing ready:** `False`

## Aggregate Metrics (Measured)

| Metric | Measured Value | Detail |
| --- | --- | --- |
| Scenario pass rate | **100.0%** | 18 / 18 scenarios |
| Sample document parse check | **100.0%** | 3 / 3 files (PDF, XLSX, DOCX) |
| Extraction field accuracy | **100.0%** | 175 / 175 fields |
| Intent routing accuracy | **100.0%** | 18 / 18 scenarios |
| Top-1 winner accuracy | **100.0%** | 18 / 18 scenarios |
| Exact ranking accuracy | **100.0%** | 18 / 18 scenarios |
| Policy & hard-gate accuracy | **100.0%** | 18 / 18 scenarios |
| Tool execution success | **100.0%** | 190 / 190 audited tool calls |
| Evidence grounding | **100.0%** | 18 / 18 scenarios (0 hallucinated POs) |
| Confidentiality compliance | **100.0%** | 18 / 18 final drafts clean |
| Workflow completion | **100.0%** | 18 / 18 completed end-to-end |
| Fault recovery scenarios | **100.0%** | 2 / 2 injected fault scenarios recovered |
| Latency (avg / p50 / p95) | **323.12 / 85.25 / 4319.23 ms** | Per-scenario end-to-end graph execution |

## Real Sample Quotation Parsing Check

| File | Parser | Passed | Chars | Formula Evals | Time (ms) |
| --- | --- | --- | --- | --- | --- |
| `vendor_a_apex_500_laptops.pdf` | `pymupdf` | PASS | 1274 | 0 | 11.05 |
| `vendor_b_technova_500_laptops.xlsx` | `openpyxl` | PASS | 814 | 3 | 12.41 |
| `vendor_c_vertex_500_laptops.docx` | `python-docx` | PASS | 911 | 0 | 19.47 |

## Scenario-by-Scenario Results

| Scenario | Category | Status | Winner (Exp / Act) | Revs | Latency (ms) |
| --- | --- | --- | --- | --- | --- |
| `S01_demo_500_laptops_balanced` | `scoring_and_routing` | PASS | `VND-A-APEX` / `VND-A-APEX` | 0 | 159.56 |
| `S02_demo_500_laptops_price_heavy` | `reweighting` | PASS | `VND-B-TECHNOVA` / `VND-B-TECHNOVA` | 0 | 118.31 |
| `S03_demo_500_laptops_negotiate_approve` | `negotiation_hitl` | PASS | `VND-A-APEX` / `VND-A-APEX` | 1 | 122.19 |
| `S04_demo_500_laptops_negotiate_reject` | `negotiation_hitl` | PASS | `VND-A-APEX` / `VND-A-APEX` | 1 | 85.25 |
| `S05_demo_500_laptops_request_changes` | `negotiation_hitl` | PASS | `VND-A-APEX` / `VND-A-APEX` | 2 | 110.13 |
| `S06_inactive_vendor_hard_gate` | `policy_gating` | PASS | `VND-A-APEX` / `VND-A-APEX` | 0 | 105.78 |
| `S07_mixed_currency_exclusion` | `policy_gating` | PASS | `VND-A-APEX` / `VND-A-APEX` | 0 | 71.32 |
| `S08_missing_history_renormalization` | `missing_data` | PASS | `VND-NEW-CO` / `VND-NEW-CO` | 0 | 61.42 |
| `S09_missing_required_field_needs_review` | `extraction_validation` | PASS | `VND-A-APEX` / `VND-A-APEX` | 0 | 87.28 |
| `S10_arithmetic_mismatch_flagged` | `extraction_validation` | PASS | `VND-B-TECHNOVA` / `VND-B-TECHNOVA` | 0 | 83.39 |
| `S11_extraction_failure_no_text` | `extraction_validation` | PASS | `VND-A-APEX` / `VND-A-APEX` | 0 | 71.71 |
| `S12_all_vendors_disqualified` | `policy_gating` | PASS | `NONE` / `NONE` | 0 | 44.48 |
| `S13_servers_cfo_tier` | `approval_thresholds` | PASS | `VND-D-CLOUDCORE` / `VND-D-CLOUDCORE` | 1 | 65.95 |
| `S14_networking_mid_tier` | `approval_thresholds` | PASS | `VND-E-NETBRIDGE` / `VND-E-NETBRIDGE` | 0 | 53.66 |
| `S15_peripherals_dept_tier` | `approval_thresholds` | PASS | `VND-F-PERIPHERIX` / `VND-F-PERIPHERIX` | 0 | 64.46 |
| `S16_competitor_leak_auto_retry` | `safety_and_review` | PASS | `VND-A-APEX` / `VND-A-APEX` | 2 | 95.32 |
| `S17_transient_llm_failure_recovery` | `fault_recovery` | PASS | `VND-A-APEX` / `VND-A-APEX` | 1 | 4319.23 |
| `S18_fast_delivery_priority` | `reweighting` | PASS | `VND-A-APEX` / `VND-A-APEX` | 0 | 96.76 |

> Note: Figures above are generated directly by `uv run python -m scripts.run_eval`. In `offline` mode, LLM calls use scenario-backed stubs (so extraction/ranking/policy logic, real document parsing, LangGraph orchestration, tool auditing, grounding, confidentiality checks, and HITL flows are measured without external API latency). Run `--mode live` with `GEMINI_API_KEY` to benchmark live LLM extraction & reasoning.
