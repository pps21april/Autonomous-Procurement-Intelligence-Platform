"""CLI runner for the Day 7 ProcureAI evaluation benchmark.

Usage:
    uv run python -m scripts.run_eval --mode offline
    uv run python -m scripts.run_eval --mode live
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from app.services.eval_service import (
    DEFAULT_SCENARIOS_PATH,
    EvalMode,
    run_evaluation_benchmark,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the ProcureAI evaluation benchmark.")
    parser.add_argument(
        "--mode",
        choices=("offline", "live"),
        default="offline",
        help="Evaluation mode: 'offline' (CI/reproducible) or 'live' (Gemini + ChromaDB).",
    )
    parser.add_argument(
        "--scenarios",
        type=Path,
        default=DEFAULT_SCENARIOS_PATH,
        help="Path to the golden scenarios JSON dataset.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("reports"),
        help="Directory to write eval_results_<mode>.json and eval_summary.md.",
    )
    parser.add_argument(
        "--min-pass-rate",
        type=float,
        default=100.0,
        help="Fail with non-zero exit code if scenario pass rate is below this percentage.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    mode: EvalMode = args.mode
    payload = asyncio.run(
        run_evaluation_benchmark(
            mode=mode,
            scenarios_path=args.scenarios,
            output_dir=args.output_dir,
        )
    )
    metrics = payload["metrics"]
    print(json.dumps(metrics, indent=2))
    print(
        f"\nWrote {args.output_dir / f'eval_results_{mode}.json'} and "
        f"{args.output_dir / 'eval_summary.md'}"
    )
    pass_rate = metrics["scenario_pass_rate_pct"] or 0.0
    if pass_rate < args.min_pass_rate:
        print(
            f"FAIL: Scenario pass rate {pass_rate}% < threshold {args.min_pass_rate}%",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
