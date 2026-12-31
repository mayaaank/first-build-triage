"""Live grounding evaluation script (separate from mocked pytest unit tests).

Runs the clinic problem plus all three examples from examples.json 3 times each
against the configured Gemini model and prints every raw output and schema check.
Never prints GEMINI_API_KEY.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from schema import TriageResult
from triage import call_gemini, get_config

ROOT = Path(__file__).resolve().parent
EXAMPLES_PATH = ROOT / "examples.json"
RUNS_PER_INPUT = 3

CLINIC_PROBLEM = (
    "Every Monday our small clinic reception team prints a list of missed "
    "appointments from the booking calendar, looks up each patient phone number "
    "in a separate spreadsheet, calls or texts them one by one, and writes the "
    "outcome on a sticky note for the afternoon receptionist to update later."
)


def main() -> int:
    api_key, model_name = get_config()
    examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))

    cases: list[tuple[str, str]] = [("clinic-missed-appointments", CLINIC_PROBLEM)]
    for item in examples:
        cases.append((item["id"], item["problem"]))

    print(f"Model: {model_name}")
    print(f"Cases: {len(cases)} | Runs per case: {RUNS_PER_INPUT} | Total calls: {len(cases) * RUNS_PER_INPUT}")
    print("=" * 80)

    summary: list[tuple[str, int, str]] = []
    any_failure = False

    for case_id, problem in cases:
        for run_idx in range(1, RUNS_PER_INPUT + 1):
            print(f"\n### CASE: {case_id} | RUN {run_idx}/{RUNS_PER_INPUT}")
            try:
                raw = call_gemini(f"Business problem:\n{problem}", api_key, model_name)
                print(raw)
                parsed = TriageResult.model_validate_json(raw)
                status_line = f"SCHEMA PASS (status={parsed.status}, steps={len(parsed.steps)}, questions={len(parsed.questions)})"
            except Exception as exc:
                safe_msg = str(exc).replace(api_key, "[REDACTED]")
                status_line = f"FAIL ({type(exc).__name__}): {safe_msg}"
                any_failure = True
            print(f"--> {status_line}")
            summary.append((case_id, run_idx, status_line))

    print("\n" + "=" * 80)
    print("SUMMARY")
    for case_id, run_idx, status_line in summary:
        print(f"- {case_id} [run {run_idx}]: {status_line}")

    return 1 if any_failure else 0


if __name__ == "__main__":
    sys.exit(main())
