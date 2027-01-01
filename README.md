# First-Build Triage Tool

> **Independent demo, not a Ubisar product. Do not paste confidential information.**

A small Streamlit + Gemini prototype that turns one repetitive business problem into a draft **first-build recommendation** for a human reviewer with about two minutes. A valid first build may be a **non-AI fix** (shared tracker, checklist, template, or spreadsheet formula) whenever AI is unnecessary.

- **Live demo:** https://first-build-triage-nqgbvypejavkxrg6ij2jo7.streamlit.app/
- **Repository:** https://github.com/mayaaank/first-build-triage

---

## Problem

Small and mid-sized teams often know a workflow feels slow or messy, but jump straight to building automation or AI before mapping the steps, finding the bottleneck, or listing what they are assuming. This tool produces a structured, reviewable draft — or asks three clarifying questions (`needs_info`) when the input is too vague to recommend safely.

---

## Request Path

```mermaid
flowchart LR
    UI["Streamlit UI (app.py)"] --> Check["Input & Quota Check"]
    Check -->|"< 50 chars"| Short["Fixed needs_info (no model call)"]
    Check -->|"> 1,500 chars"| Err["Plain length error (no model call)"]
    Check -->|"50–1,500 chars"| LLM["Gemini API (triage.py)"]
    LLM --> Val["Pydantic Validation (schema.py)"]
    Val -->|"Invalid JSON (retry once)"| LLM
    Val -->|"503 / timeout (1.5s backoff, retry once)"| LLM
    Val --> View["Structured Result View"]
```

There is no database, login, RAG pipeline, file upload, or PDF export. Saved examples in `examples.json` load directly without calling the model.

---

## Project Structure

| File | Responsibility |
|---|---|
| `app.py` | Streamlit UI, wireframe SVG example cards, subtle CSS entrance animations (`prefers-reduced-motion` aware), in-memory rate limits, same-session duplicate reuse, result rendering |
| `triage.py` | `SYSTEM_PROMPT`, `google-genai` call (`response_mime_type="application/json"`, `temperature=0.2`, `max_output_tokens=1024`, `30s` HTTP timeout), strict retry policy, safe error categories, status/type-only logging |
| `schema.py` | Pydantic v2 contract (`ScoreItem`, `Scores`, `TriageResult`), `extra="forbid"`, cross-field `@model_validator`, input trimming/length checks, deterministic short-input `needs_info` |
| `examples.json` | Three saved, hand-checked examples: recruiter candidate follow-ups, food distributor stock report, accounting firm chasing invoices |
| `tests/test_triage.py` | 42 unit tests with a mocked model covering bounds, cross-field rules, retry policies per HTTP status, secret-free logging, quota logic, `max_output_tokens`, and `examples.json` |
| `eval_live.py` | Standalone live grounding evaluation script (separate from `pytest`) that runs the clinic problem + 3 examples 3 times each |
| `.streamlit/config.toml` | Native light editorial theme (`#FAF9F7`, `#F0EDE8`, `#0F1115`, `#826810`, `Manrope` + `JetBrains Mono`) |
| `.streamlit/secrets.toml.example` | Safe placeholder template for required secrets |

---

## Data Contract

**Input:** `problem` (string, trimmed before checking)
- `< 50` chars → returns `needs_info` with 3 fixed questions, **no model call**
- `50–1,500` chars → calls Gemini and validates against `TriageResult`
- `> 1,500` chars → shows a plain error, **no model call**

**Output (`TriageResult`):**

| Field | Type | Rule |
|---|---|---|
| `status` | `"ok"` \| `"needs_info"` | Always present |
| `steps` | `list[str]` | 3 to 7 non-empty items when `ok`; empty `[]` when `needs_info` |
| `bottleneck` | `str \| null` | Required non-empty when `ok`; `null` when `needs_info` |
| `first_build` | `str \| null` | Required non-empty when `ok` (may be non-AI); `null` when `needs_info` |
| `scores` | `Scores \| null` | Required when `ok`: `value`, `feasibility`, `data`, `adoption`, `speed` (`score` 1–5 + `reason`); `null` when `needs_info` |
| `assumptions` | `list[str]` | Every inferred fact or unconfirmed workflow detail |
| `questions` | `list[str]` | **Always exactly 3** non-empty clarifying questions |

Extra/unknown keys are rejected (`extra="forbid"`).

---

## Setup (Local)

Requires **Python 3.12** (pinned in `.python-version`).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Copy the secrets template and add your own Gemini API key (never commit `.streamlit/secrets.toml` — it is in `.gitignore`):

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```

```toml
GEMINI_API_KEY = "your-gemini-api-key"
MODEL_NAME = "gemini-3.5-flash-lite"
```

Run the app:

```bash
streamlit run app.py
```

Run the mocked unit test suite (42 tests, no network calls):

```bash
pytest -v
```

Run the standalone live grounding evaluation (12 live Gemini calls — consumes quota):

```bash
python eval_live.py
```

---

## Failures Caught & Fixes Applied

1. **Invented timeline passed Pydantic validation**
   - *Failure:* The first live Gemini call passed schema validation (`status="ok"`, 5 steps, 3 questions), but wrote *"Can be set up and deployed in less than a day."* in `scores.speed.reason` and *"immediately"* in `scores.feasibility.reason`.
   - *Fix:* Tightened `SYSTEM_PROMPT` to forbid durations and `"immediately"` in every field, require `scores.speed.reason` to describe build dependencies instead, forbid assuming export/import/integration unless stated (or list under `assumptions` and ask in `questions`), and prefer hedged phrasing (`"could reduce"`) over definitive claims (`"eliminates"`). Audited and updated `examples.json` against the same rules.
   - *Re-test (`eval_live.py`, 12 calls on `gemini-3.5-flash-lite`):* **11/12** passed schema (1 transient `503 UNAVAILABLE`). Of the 11 completed outputs, **11/11** had zero durations/`"immediately"` and dependency-based `speed` reasons, **9/11** strictly passed the export-assumption rule (2 minor slips on the clinic prompt), and **0** used `"eliminates"` (**4/11** still used unhedged `"Reduces..."`).

2. **Blind retries & opaque errors on API failures**
   - *Failure:* Initially, every exception was retried and mapped to one generic error message, making `401/403`, `404`, `429`, `503`, and timeouts indistinguishable.
   - *Fix:* Updated `triage.py` to retry **only `503` and timeouts** (after a `1.5s` backoff), fail immediately on `400`/`401`/`403`/`404`/`429`, display safe categorized error messages, and log only `exc_type` and `status_code` — never keys, headers, or user input.

3. **Unit test reading local `.streamlit/secrets.toml`**
   - *Failure:* When `.streamlit/secrets.toml` was present locally, `test_get_config_reads_env_and_defaults_model` read the real secret before `os.environ` and surfaced it in a failed assertion diff.
   - *Fix:* Isolated `st.secrets` in the test with `monkeypatch.setattr(st, "secrets", {})`. The exposed key was rotated and confirmed absent from git history.

---

## Real-World Validation Status (Phase 2)

- **Automated tests:** 42/42 mocked unit tests passing (`pytest -v`).
- **Smoke checks on deployed app:** Verified disclaimer banner, live `needs_info` output on a vague 297-char prompt, and session quota decrement (`4 / 5` remaining).
- **Vague live input check:** *"Our team's work is very slow and messy and we want to use AI to make everything better."* (87 chars) returned `status="needs_info"` with 3 clarifying questions on attempt 1.
- **3-tester real-workflow validation (Phase 2):** *Pending — one permitted, anonymized real case and tester feedback will be added here after Phase 2 validation completes.*

---

## Built-In Cost & Rate Guards

- `max_output_tokens = 1024` per Gemini call
- `5` live calls per browser session
- `10s` cooldown between live calls
- `30` live calls per hour across the running server process (`@st.cache_resource` + `threading.Lock`)
- Same-session duplicate submit reuse (re-clicking unchanged text costs 0 calls)
- Saved examples, `< 50`-char inputs, and `> 1,500`-char inputs never call the model

---

## Known Limits

- **Structure ≠ grounding:** Pydantic enforces schema and cross-field rules, not factual truth. Unhedged phrasing (e.g., `"Reduces..."` instead of `"Could reduce..."`) and minor inferred assumptions can still appear — a human reviewer should verify every recommendation before acting on it.
- **In-memory rate limits:** The `30/hour` cap resets if Streamlit Community Cloud sleeps or restarts the container and is per-process. A new private tab resets the per-session counter (still bounded by the global cap). Set a provider-side quota or budget cap on the API key as the hard ceiling.
- **Transient upstream errors:** `gemini-3.5-flash-lite` occasionally returns `503 UNAVAILABLE`; the single `1.5s` retry handles brief spikes, not sustained outages.
- **Intentionally out of scope:** No login, database, RAG, multi-agent orchestration, file uploads, or PDF exports.
