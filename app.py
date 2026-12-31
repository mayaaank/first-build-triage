"""Streamlit UI for the First-Build Triage Tool."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import streamlit as st

from schema import (
    MAX_PROBLEM_LEN,
    MIN_PROBLEM_LEN,
    InputTooLongError,
    TriageResult,
    short_input_needs_info,
)
from triage import TriageError, run_triage

EXAMPLES_PATH = Path(__file__).parent / "examples.json"
CUSTOM_OPTION = "Custom input (calls Gemini)"


@st.cache_data
def load_examples() -> list[dict[str, Any]]:
    raw = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    for item in raw:
        TriageResult.model_validate(item["result"])
    return raw


def render_result(result: TriageResult, *, source_label: str) -> None:
    st.divider()
    st.caption(source_label)

    if result.status == "ok":
        st.subheader("Status: OK — Draft First-Build Recommendation")
        st.markdown("### Current workflow steps")
        for idx, step in enumerate(result.steps, start=1):
            st.markdown(f"{idx}. {step}")

        st.markdown("### Likely bottleneck")
        st.write(result.bottleneck)

        st.markdown("### Draft first build")
        st.success(result.first_build)

        if result.scores is not None:
            st.markdown("### Scores (1 = low, 5 = high)")
            score_rows = [
                {
                    "Dimension": name.capitalize(),
                    "Score": f"{getattr(result.scores, name).score} / 5",
                    "Reason": getattr(result.scores, name).reason,
                }
                for name in ("value", "feasibility", "data", "adoption", "speed")
            ]
            st.table(score_rows)
    else:
        st.subheader("Status: Needs info")
        st.warning(
            "There is not enough detail yet to propose a safe first build. "
            "Answer the questions below and run again."
        )

    st.markdown("### Assumptions")
    if result.assumptions:
        for item in result.assumptions:
            st.markdown(f"- {item}")
    else:
        st.write("None.")

    st.markdown("### Three clarifying questions")
    for idx, question in enumerate(result.questions, start=1):
        st.markdown(f"{idx}. {question}")


def main() -> None:
    st.set_page_config(page_title="First-Build Triage Tool", layout="centered")
    st.title("First-Build Triage Tool")
    st.info(
        "Independent demo, not a Ubisar product. Do not paste confidential information."
    )

    examples = load_examples()
    example_map = {item["title"]: item for item in examples}
    choice = st.selectbox(
        "Choose a saved example or enter your own problem",
        options=[CUSTOM_OPTION, *example_map.keys()],
    )

    if choice != CUSTOM_OPTION:
        selected = example_map[choice]
        st.text_area(
            "Problem description (saved example — no model call)",
            value=selected["problem"],
            height=130,
            disabled=True,
        )
        result = TriageResult.model_validate(selected["result"])
        render_result(result, source_label="Saved hand-checked example (no model call).")
        return

    problem = st.text_area(
        "Describe one repetitive business problem",
        placeholder=(
            "Explain the current steps, where work slows down, what tools/files are involved, "
            "and who reviews the output."
        ),
        height=150,
    )
    trimmed_len = len(problem.strip())
    st.caption(
        f"{trimmed_len} / {MAX_PROBLEM_LEN} characters (after trimming). "
        f"Under {MIN_PROBLEM_LEN} returns needs_info without calling the model."
    )

    if st.button("Triage problem", type="primary"):
        if trimmed_len > MAX_PROBLEM_LEN:
            st.error(
                f"Input is {trimmed_len} characters after trimming. "
                f"Please shorten it to {MAX_PROBLEM_LEN} characters or fewer."
            )
            return

        if trimmed_len < MIN_PROBLEM_LEN:
            render_result(
                short_input_needs_info(),
                source_label=(
                    f"Short-input check (< {MIN_PROBLEM_LEN} chars) — no model call."
                ),
            )
            return

        try:
            with st.spinner("Generating draft recommendation..."):
                result = run_triage(problem)
        except InputTooLongError as exc:
            st.error(str(exc))
            return
        except TriageError as exc:
            st.error(str(exc))
            return

        render_result(result, source_label="Live Gemini output (Pydantic-validated).")


if __name__ == "__main__":
    main()
