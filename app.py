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

ANIMATION_CSS = """
<style>
@keyframes fbt-fade-up {
  from {
    opacity: 0;
    transform: translateY(10px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@keyframes fbt-gold-sweep {
  0% { background-position: 0% 50%; }
  50% { background-position: 100% 50%; }
  100% { background-position: 0% 50%; }
}

.fbt-eyebrow {
  font-family: "JetBrains Mono", monospace;
  font-size: 0.72rem;
  font-weight: 500;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  background: linear-gradient(90deg, #826810, #C9A227, #826810);
  background-size: 200% auto;
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
  margin-bottom: 0.25rem;
  animation: fbt-fade-up 0.55s ease-out both, fbt-gold-sweep 6s ease-in-out infinite;
}

.fbt-subtitle {
  color: #4A4D55;
  font-size: 1.02rem;
  line-height: 1.55;
  margin-top: -0.35rem;
  margin-bottom: 1.1rem;
  animation: fbt-fade-up 0.65s ease-out 0.12s both;
}

[data-testid="stHeadingWithActionElements"] h1 {
  animation: fbt-fade-up 0.6s ease-out 0.05s both;
}

[data-testid="stVerticalBlockBorderWrapper"],
[data-testid="stMetric"],
[data-testid="stAlertContainer"] {
  animation: fbt-fade-up 0.5s ease-out 0.1s both;
}

@media (prefers-reduced-motion: reduce) {
  .fbt-eyebrow,
  .fbt-subtitle,
  .fbt-card,
  .fbt-card-svg,
  [data-testid="stHeadingWithActionElements"] h1,
  [data-testid="stVerticalBlockBorderWrapper"],
  [data-testid="stMetric"],
  [data-testid="stAlertContainer"] {
    animation: none !important;
    transition: none !important;
    opacity: 1 !important;
    transform: none !important;
  }
}

.fbt-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.85rem;
  margin: 0.25rem 0 1.2rem 0;
}

@media (max-width: 720px) {
  .fbt-grid {
    grid-template-columns: 1fr;
  }
}

.fbt-card {
  background: #FCFBF8;
  border: 1px solid #E2DDD4;
  border-radius: 0.65rem;
  padding: 0.95rem 0.95rem 0.9rem 0.95rem;
  transition: border-color 0.25s ease, transform 0.25s ease, background-color 0.25s ease;
  animation: fbt-fade-up 0.55s ease-out 0.14s both;
}

.fbt-card:hover {
  border-color: #C9A227;
  transform: translateY(-2px);
}

.fbt-card-active {
  background: #F7F1E3;
  border-color: #826810;
}

.fbt-card-svg {
  width: 100%;
  height: auto;
  display: block;
  margin-bottom: 0.65rem;
}

.fbt-card-tag {
  font-family: "JetBrains Mono", monospace;
  font-size: 0.65rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #826810;
  margin-bottom: 0.2rem;
}

.fbt-card-title {
  font-family: "Manrope", system-ui, sans-serif;
  font-size: 0.9rem;
  font-weight: 600;
  color: #0F1115;
  margin: 0 0 0.25rem 0;
  line-height: 1.3;
}

.fbt-card-desc {
  font-family: "Manrope", system-ui, sans-serif;
  font-size: 0.78rem;
  color: #555963;
  margin: 0;
  line-height: 1.45;
}
</style>
"""

WORKFLOW_CARD_META: list[dict[str, str]] = [
    {
        "id": "recruiter-followups",
        "title": "Recruiter candidate follow-ups",
        "tag": "Client & people flow",
        "desc": "Pipeline updates split across email, LinkedIn, Slack, and a shared sheet.",
        "svg": (
            '<svg class="fbt-card-svg" viewBox="0 0 220 96" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
            '<polygon points="36,16 112,16 130,34 130,80 36,80" stroke="#0F1115" stroke-opacity="0.14" stroke-width="1"/>'
            '<polygon points="26,22 102,22 120,40 120,84 26,84" stroke="#0F1115" stroke-opacity="0.28" stroke-width="1"/>'
            '<path d="M26 53 H72" stroke="#C9A227" stroke-width="1.6"/>'
            '<path d="M40 38 L58 53 L40 68" stroke="#0F1115" stroke-opacity="0.26" stroke-width="1"/>'
            '<circle cx="72" cy="53" r="5" fill="#C9A227"/>'
            '<line x1="77" y1="53" x2="152" y2="53" stroke="#0F1115" stroke-opacity="0.18" stroke-width="1"/>'
            '<rect x="152" y="34" width="40" height="38" rx="4" stroke="#C9A227" stroke-opacity="0.65" fill="#F7F1E3"/>'
            '<path d="M163 59 L170 52 L175 56 L182 47" stroke="#826810" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'
            '<path d="M177 47 H182 V52" stroke="#826810" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'
            "</svg>"
        ),
    },
    {
        "id": "food-distributor-stock",
        "title": "Food distributor stock report",
        "tag": "Inventory & supply",
        "desc": "Two warehouse CSV exports merged by hand with mismatched SKU labels.",
        "svg": (
            '<svg class="fbt-card-svg" viewBox="0 0 220 96" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
            '<polygon points="64,18 92,8 120,18 92,28" stroke="#0F1115" stroke-opacity="0.14" stroke-width="1"/>'
            '<polygon points="48,30 76,20 104,30 76,40" stroke="#0F1115" stroke-opacity="0.24" stroke-width="1"/>'
            '<polygon points="32,46 60,36 88,46 60,56" stroke="#C9A227" stroke-width="1.4"/>'
            '<path d="M32,46 V72 L60,82 V56 M88,46 V72 L60,82" stroke="#0F1115" stroke-opacity="0.34" stroke-width="1"/>'
            '<path d="M32,46 L60,56 L88,46" stroke="#C9A227" stroke-width="1.3"/>'
            '<circle cx="60" cy="56" r="3.5" fill="#C9A227"/>'
            '<line x1="88" y1="53" x2="152" y2="53" stroke="#0F1115" stroke-opacity="0.18" stroke-width="1"/>'
            '<rect x="152" y="34" width="40" height="38" rx="4" stroke="#C9A227" stroke-opacity="0.65" fill="#F7F1E3"/>'
            '<polygon points="163,49 172,44 181,49 172,54" stroke="#826810" stroke-width="1.3"/>'
            '<path d="M163,49 V59 L172,64 V54 M181,49 V59 L172,64" stroke="#826810" stroke-width="1.3"/>'
            "</svg>"
        ),
    },
    {
        "id": "accounting-invoice-chasing",
        "title": "Accounting firm chasing invoices",
        "tag": "Finance & admin",
        "desc": "Weekly unpaid-invoice downloads reconciled against unreferenced transfers.",
        "svg": (
            '<svg class="fbt-card-svg" viewBox="0 0 220 96" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
            '<rect x="38" y="16" width="84" height="58" rx="5" stroke="#0F1115" stroke-opacity="0.14" stroke-width="1"/>'
            '<rect x="26" y="24" width="84" height="58" rx="5" stroke="#0F1115" stroke-opacity="0.3" stroke-width="1"/>'
            '<line x1="26" y1="38" x2="110" y2="38" stroke="#0F1115" stroke-opacity="0.24" stroke-width="1"/>'
            '<line x1="54" y1="24" x2="54" y2="82" stroke="#0F1115" stroke-opacity="0.16" stroke-width="1"/>'
            '<line x1="82" y1="24" x2="82" y2="82" stroke="#0F1115" stroke-opacity="0.16" stroke-width="1"/>'
            '<line x1="34" y1="51" x2="46" y2="51" stroke="#0F1115" stroke-opacity="0.22" stroke-width="1.2"/>'
            '<line x1="62" y1="51" x2="74" y2="51" stroke="#C9A227" stroke-width="2.2" stroke-linecap="round"/>'
            '<line x1="90" y1="51" x2="102" y2="51" stroke="#0F1115" stroke-opacity="0.22" stroke-width="1.2"/>'
            '<line x1="62" y1="66" x2="74" y2="66" stroke="#0F1115" stroke-opacity="0.22" stroke-width="1.2"/>'
            '<line x1="110" y1="53" x2="152" y2="53" stroke="#0F1115" stroke-opacity="0.18" stroke-width="1"/>'
            '<rect x="152" y="34" width="40" height="38" rx="4" stroke="#C9A227" stroke-opacity="0.65" fill="#F7F1E3"/>'
            '<rect x="163" y="45" width="18" height="16" rx="2" stroke="#826810" stroke-width="1.3"/>'
            '<path d="M163 49 L172 55 L181 49" stroke="#826810" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>'
            "</svg>"
        ),
    },
]


def render_workflow_cards(active_id: str | None) -> None:
    """Render minimalist layered wireframe SVG cards matching the saved examples."""
    parts = ['<div class="fbt-grid">']
    for card in WORKFLOW_CARD_META:
        active_cls = " fbt-card-active" if card["id"] == active_id else ""
        parts.append(
            f'<div class="fbt-card{active_cls}">'
            f'{card["svg"]}'
            f'<div class="fbt-card-tag">{card["tag"]}</div>'
            f'<p class="fbt-card-title">{card["title"]}</p>'
            f'<p class="fbt-card-desc">{card["desc"]}</p>'
            "</div>"
        )
    parts.append("</div>")
    st.html("".join(parts))


def inject_animations() -> None:
    """Apply subtle CSS entrance and eyebrow sweep animations (no JS)."""
    st.markdown(ANIMATION_CSS, unsafe_allow_html=True)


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
    inject_animations()
    st.markdown(
        '<div class="fbt-eyebrow">Workflow Triage &middot; Draft Review</div>',
        unsafe_allow_html=True,
    )
    st.title("First-Build Triage Tool")
    st.markdown(
        '<p class="fbt-subtitle">'
        "Turn one repetitive business problem into a draft first-build recommendation "
        "for a human to review."
        "</p>",
        unsafe_allow_html=True,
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
    cards_slot = st.empty()

    with st.container(border=True):
        choice = st.selectbox(
            "Choose a saved example or enter your own problem",
            options=[CUSTOM_OPTION, *example_map.keys()],
        )

        active_id = example_map[choice]["id"] if choice != CUSTOM_OPTION else None
        with cards_slot:
            render_workflow_cards(active_id)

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
