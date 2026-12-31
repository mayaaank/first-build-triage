"""Streamlit UI for the First-Build Triage Tool."""

from __future__ import annotations

import json
import math
import threading
import time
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

MAX_CALLS_PER_SESSION = 5
COOLDOWN_SECONDS = 10
MAX_GLOBAL_CALLS_PER_HOUR = 30
GLOBAL_WINDOW_SECONDS = 3600

SCORE_DIMENSIONS = ("value", "feasibility", "data", "adoption", "speed")


@st.cache_data
def load_examples() -> list[dict[str, Any]]:
    raw = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    for item in raw:
        TriageResult.model_validate(item["result"])
    return raw


@st.cache_resource
def get_global_rate_state() -> dict[str, Any]:
    """Process-wide in-memory call timestamps shared across browser sessions."""
    return {"lock": threading.Lock(), "timestamps": []}


def check_and_record_quota(
    *,
    session_calls: int,
    last_call_ts: float | None,
    global_timestamps: list[float],
    now: float,
    max_session_calls: int = MAX_CALLS_PER_SESSION,
    cooldown_seconds: int = COOLDOWN_SECONDS,
    max_global_calls_per_hour: int = MAX_GLOBAL_CALLS_PER_HOUR,
    global_window_seconds: int = GLOBAL_WINDOW_SECONDS,
) -> tuple[bool, str | None]:
    """Prune expired global timestamps and check session/cooldown/hourly caps.

    Appends `now` to `global_timestamps` only when allowed.
    """
    cutoff = now - global_window_seconds
    global_timestamps[:] = [ts for ts in global_timestamps if ts > cutoff]

    if session_calls >= max_session_calls:
        return (
            False,
            f"You have reached the {max_session_calls} live-call limit for this session. "
            "Saved examples still work without calling the model.",
        )

    if last_call_ts is not None:
        elapsed = now - last_call_ts
        if elapsed < cooldown_seconds:
            wait_for = max(1, math.ceil(cooldown_seconds - elapsed))
            return (
                False,
                f"Please wait {wait_for} second{'s' if wait_for != 1 else ''} "
                "before running another live check.",
            )

    if len(global_timestamps) >= max_global_calls_per_hour:
        return (
            False,
            "This public demo has reached its hourly live-call limit "
            f"({max_global_calls_per_hour}/hour). Saved examples still work — please try again later.",
        )

    global_timestamps.append(now)
    return True, None


def render_result(result: TriageResult, *, source_label: str) -> None:
    st.divider()
    st.caption(source_label)

    if result.status == "ok":
        st.subheader("Status: OK — Draft First-Build Recommendation")

        with st.container(border=True):
            st.markdown("#### Draft first build")
            st.success(result.first_build)
            st.markdown("#### Likely bottleneck")
            st.write(result.bottleneck)

        if result.scores is not None:
            st.markdown("#### Readiness snapshot")
            metric_cols = st.columns(len(SCORE_DIMENSIONS))
            for col, name in zip(metric_cols, SCORE_DIMENSIONS):
                item = getattr(result.scores, name)
                col.metric(label=name.capitalize(), value=f"{item.score} / 5")

        with st.container(border=True):
            st.markdown("#### Current workflow steps")
            for idx, step in enumerate(result.steps, start=1):
                st.markdown(f"{idx}. {step}")

        if result.scores is not None:
            st.markdown("#### Score rationale")
            score_rows = [
                {
                    "Dimension": name.capitalize(),
                    "Score": f"{getattr(result.scores, name).score} / 5",
                    "Reason": getattr(result.scores, name).reason,
                }
                for name in SCORE_DIMENSIONS
            ]
            st.table(score_rows)
    else:
        st.subheader("Status: Needs info")
        st.warning(
            "There is not enough detail yet to propose a safe first build. "
            "Answer the questions below and run again."
        )

    assumptions_col, questions_col = st.columns(2)
    with assumptions_col:
        with st.container(border=True):
            st.markdown("#### Assumptions")
            if result.assumptions:
                for item in result.assumptions:
                    st.markdown(f"- {item}")
            else:
                st.write("None.")

    with questions_col:
        with st.container(border=True):
            st.markdown("#### Three clarifying questions")
            for idx, question in enumerate(result.questions, start=1):
                st.markdown(f"{idx}. {question}")


def main() -> None:
    st.set_page_config(page_title="First-Build Triage Tool", layout="centered")
    st.caption("`WORKFLOW TRIAGE · DRAFT REVIEW`")
    st.title("First-Build Triage Tool")
    st.markdown(
        "Turn one repetitive business problem into a draft first-build recommendation "
        "for a human to review."
    )
    st.info(
        "Independent demo, not a Ubisar product. Do not paste confidential information."
    )

    st.session_state.setdefault("live_calls", 0)
    st.session_state.setdefault("last_call_ts", None)
    st.session_state.setdefault("last_live_problem", None)
    st.session_state.setdefault("last_live_result", None)

    examples = load_examples()
    example_map = {item["title"]: item for item in examples}

    with st.container(border=True):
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
            example_result = TriageResult.model_validate(selected["result"])
        else:
            example_result = None
            problem = st.text_area(
                "Describe one repetitive business problem",
                placeholder=(
                    "Explain the current steps, where work slows down, what tools/files are involved, "
                    "and who reviews the output."
                ),
                height=150,
            )
            trimmed = problem.strip()
            trimmed_len = len(trimmed)
            quota_caption = st.empty()

            def update_quota_caption() -> None:
                remaining = max(0, MAX_CALLS_PER_SESSION - st.session_state["live_calls"])
                quota_caption.caption(
                    f"{trimmed_len} / {MAX_PROBLEM_LEN} characters (after trimming). "
                    f"Under {MIN_PROBLEM_LEN} returns needs_info without calling the model. "
                    f"Live calls left this session: {remaining} / {MAX_CALLS_PER_SESSION}."
                )

            update_quota_caption()
            submitted = st.button("Triage problem", type="primary")

    if choice != CUSTOM_OPTION and example_result is not None:
        render_result(
            example_result,
            source_label="Saved hand-checked example (no model call).",
        )
        return

    if not submitted:
        return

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

    if (
        st.session_state["last_live_problem"] == trimmed
        and st.session_state["last_live_result"] is not None
    ):
        render_result(
            st.session_state["last_live_result"],
            source_label="Reused result from this session (no extra model call).",
        )
        return

    now = time.monotonic()
    global_state = get_global_rate_state()
    with global_state["lock"]:
        allowed, limit_message = check_and_record_quota(
            session_calls=st.session_state["live_calls"],
            last_call_ts=st.session_state["last_call_ts"],
            global_timestamps=global_state["timestamps"],
            now=now,
        )
    if not allowed:
        st.error(limit_message or "Live-call limit reached. Please try again later.")
        return

    st.session_state["live_calls"] += 1
    st.session_state["last_call_ts"] = now
    update_quota_caption()

    try:
        with st.spinner("Generating draft recommendation..."):
            result = run_triage(problem)
    except InputTooLongError as exc:
        st.error(str(exc))
        return
    except TriageError as exc:
        st.error(str(exc))
        return

    st.session_state["last_live_problem"] = trimmed
    st.session_state["last_live_result"] = result
    render_result(result, source_label="Live Gemini output (Pydantic-validated).")


if __name__ == "__main__":
    main()
