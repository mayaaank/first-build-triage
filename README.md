# First-Build Triage Tool

> **Independent demo, not a Ubisar product. Do not paste confidential information.**
>
> **Status:** The evaluations documented here use made-up workflows.

A small Streamlit + Gemini prototype that turns one messy, repetitive business problem into a draft **first-build recommendation** for a human to review in about two minutes. A recommended first build may be a **non-AI fix** (shared tracker, checklist, template, or spreadsheet formula) whenever AI is not needed.

- **Live demo:** https://first-build-triage-nqgbvypejavkxrg6ij2jo7.streamlit.app/
- **Repository:** https://github.com/mayaaank/first-build-triage

---

## What It Does

You paste one repetitive business problem (`50–1,500` characters after trimming), or pick one of three saved examples (loaded with zero model calls). The tool returns a strict, Pydantic-validated JSON draft rendered as:

- **Status:** `ok` (draft recommendation) or `needs_info` (too vague to recommend safely)
- **Current workflow steps** (3–7 steps when `ok`)
- **Likely bottleneck**
- **Draft first build** (non-AI fixes allowed)
- **Five readiness scores (1–5) with short reasons:** Value, Feasibility, Data, Adoption, Speed
- **Assumptions:** inferred facts or unconfirmed details the draft depends on
- **Three clarifying questions** (always exactly 3)

Inputs under **50 characters** after trimming return `needs_info` with 3 fixed questions and no model call. Inputs over **1,500 characters** show a plain error and no model call.

```mermaid
flowchart LR
    UI["Streamlit UI (app.py)"] --> Check["Input & Quota Check"]
    Check -->|"< 50 chars"| Short["Fixed needs_info (no model call)"]
    Check -->|"> 1,500 chars"| Err["Length error (no model call)"]
    Check -->|"50–1,500 chars"| LLM["Gemini API (triage.py)"]
    LLM --> Val["Pydantic Validation (schema.py)"]
    Val -->|"Invalid JSON (retry once)"| LLM
    Val -->|"503 / timeout (1.5s backoff, retry once)"| LLM
    Val --> View["Result View"]
```

---

## Files

| File | Responsibility |
|---|---|
| `app.py` | Streamlit UI, wireframe SVG example cards, in-memory rate limits, duplicate-input reuse, result rendering |
| `triage.py` | `SYSTEM_PROMPT`, Gemini API call (`response_mime_type="application/json"`, `temperature=0.2`, `max_output_tokens=1024`, `30s` timeout), retry policy, safe error categories, status/type-only logging |
| `schema.py` | Pydantic v2 models (`ScoreItem`, `Scores`, `TriageResult`), `extra="forbid"`, cross-field validator, input bounds, deterministic short-input `needs_info` |
| `examples.json` | Three saved, hand-checked made-up examples (recruiter follow-ups, food distributor stock report, accounting firm chasing invoices) |
| `tests/test_triage.py` | 42 mocked unit tests (no network calls) |
| `eval_live.py` | Standalone live evaluation script (runs made-up clinic problem + 3 examples × 3 runs each) |
| `.streamlit/config.toml` | Native light theme (`#FAF9F7`, `#F0EDE8`, `#0F1115`, `#826810`, `Manrope` + `JetBrains Mono`) |
| `.streamlit/secrets.toml.example` | Safe placeholder template for required secrets |

---

## How to Run It

Requires **Python 3.12** (pinned in `.python-version`).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a local secrets file from the example template and add your own Gemini API key (never commit `.streamlit/secrets.toml` — it is listed in `.gitignore`):

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```

Edit `.streamlit/secrets.toml`:

```toml
GEMINI_API_KEY = "your-own-gemini-api-key"
MODEL_NAME = "gemini-3.5-flash-lite"
```

Start the app:

```bash
streamlit run app.py
```

Run mocked unit tests (42 tests, no API key or network required):

```bash
pytest -v
```

Run the standalone live evaluation script (12 live calls — uses API quota):

```bash
python eval_live.py
```

---

## Testing Status

- **Mocked unit tests (`pytest -v`):** 42/42 passing (input bounds, cross-field schema validation, retry policies for `400`/`401`/`403`/`404`/`429`/`503`/timeout, status/type-only logging, quota caps, `max_output_tokens`, `examples.json`).
- **Earlier-prompt live evaluation (`eval_live.py`):** 12 calls across 4 made-up problems (clinic missed appointments + the 3 saved examples) → **11/12** passed schema validation (1 transient `503 UNAVAILABLE`). All 11 completed outputs had zero durations/`"immediately"` and dependency-based `speed` reasons; **0** used `"eliminates"`, **4/11** still used unhedged `"Reduces..."`.
- **Vague live input check:** *"Our team's work is very slow and messy and we want to use AI to make everything better."* (87 chars) returned `needs_info` with 3 clarifying questions.
- **Deployed Streamlit check:** Confirmed banner, saved examples (no model call), live `needs_info` output, and session quota display (`4 / 5` remaining).
- **Seven-output evaluation with a reverted rule:** This evaluation used a stricter collection rule that has since been reverted. It ran a stand-in marketing scenario three times and the clinic and three saved-example inputs once each. All seven outputs passed schema validation. One marketing run still proposed a reporting sheet without explaining how to reduce manual collection.
- **Current-prompt spot check:** The clinic input and the same stand-in weekly reporting input both passed schema validation. The clinic draft focused on replacing sticky-note handoffs. The reporting draft offered a template or automated import and raised the unverified export or integration dependency in its assumptions and questions.

---

## Known Limits

- **Limited workflow validation:** The documented checks use made-up inputs and evaluate model responses. Real-world time savings remain unmeasured.
- **No automatic syncing:** The tool suggests first builds as text drafts; it does not connect to or sync data between external apps.
- **Manual collection can remain the bottleneck:** The current prompt asks the model to address collection and consider a dashboard or connector before suggesting another manual spreadsheet. A draft can still propose a template without explaining how it would reduce manual work. The prompt asks the model to put connection dependencies in `assumptions` and ask about support in `questions`. The tool cannot verify connector support.
- **Data intake can be unclear:** A first build may propose an automated import before connector support is confirmed, or omit how existing data would get into a new tracker.
- **It does not know whether a printed list can be exported:** For example, when a problem says a team *prints* a list from a booking calendar, the tool cannot verify what that system supports. Even with prompt rules telling it not to assume exports/imports/integrations, it can still mention exporting in steps, assumptions, or questions (observed in 2 of the 3 made-up clinic runs with an earlier prompt).
- **Schema validation is not fact-checking:** Pydantic checks structure and cross-field rules, not factual grounding. Unhedged phrasing (such as `"Reduces..."` instead of `"Could reduce..."`) and inferred assumptions can still appear — a human must review every output.
- **In-memory rate limits:** Caps (`5` live calls/session, `10s` cooldown, `30` calls/hour global, `max_output_tokens=1024`) reset when Streamlit Community Cloud sleeps or restarts the container, and a new private tab resets the per-session count. Set a provider-side quota or budget cap on the API key as the hard limit.
- **Upstream outages:** `gemini-3.5-flash-lite` occasionally returns `503 UNAVAILABLE`. The tool retries `503` and timeouts once after `1.5s`, and fails immediately on `400`, `401`, `403`, `404`, and `429`. Logs record only exception type and status code — never keys, headers, or user input.
- **Out of scope:** No login, database, file upload, RAG, multiple agents, or PDF export.
