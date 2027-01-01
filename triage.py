"""Prompt definition, Gemini model call, timeout, and retry logic."""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable
from typing import Any

from google import genai
from google.genai import types
from pydantic import ValidationError

from schema import (
    MIN_PROBLEM_LEN,
    TriageResult,
    normalize_problem,
    short_input_needs_info,
)

logger = logging.getLogger(__name__)

DEFAULT_MODEL_NAME = "gemini-3.5-flash-lite"
REQUEST_TIMEOUT_SECONDS = 30
MAX_OUTPUT_TOKENS = 1024
MAX_ATTEMPTS = 2
RETRY_BACKOFF_SECONDS = 1.5

SYSTEM_PROMPT = """You are a practical operations analyst creating a draft first-build recommendation for you or your team.

Return JSON ONLY that matches this exact structure (no markdown fences, no extra keys, no prose outside JSON):
{
  "status": "ok" | "needs_info",
  "steps": [string, ...],
  "bottleneck": string | null,
  "first_build": string | null,
  "scores": {
    "value": {"score": 1-5, "reason": string},
    "feasibility": {"score": 1-5, "reason": string},
    "data": {"score": 1-5, "reason": string},
    "adoption": {"score": 1-5, "reason": string},
    "speed": {"score": 1-5, "reason": string}
  } | null,
  "assumptions": [string, ...],
  "questions": [string, string, string]
}

Hard rules:
- If status is "ok":
  - "steps" must have 3 to 7 concise steps describing the current workflow.
  - "bottleneck" and "first_build" must be non-empty strings.
  - "scores" must include all 5 dimensions (value, feasibility, data, adoption, speed), each with an integer score from 1 to 5 and a brief reason grounded in the input.
- If the problem is too vague to describe at least 3 concrete workflow steps or recommend a sensible first build:
  - Set "status" to "needs_info".
  - Set "steps" to [], "bottleneck" to null, "first_build" to null, "scores" to null.
- "questions" must ALWAYS contain exactly 3 short, specific questions that would clarify missing details.
- NEVER invent savings, costs, prices, percentages, ROI, headcount, or delivery timelines that are not explicitly stated in the user input.
- NEVER state durations (e.g., hours, days, weeks, minutes, "less than a day") or "immediately" in ANY field. For the "speed" score reason, explain what the build depends on instead (such as agreeing on fields, getting sample data, or confirming access).
- NEVER assume a system can export, import, sync, or integrate unless the user input explicitly states it. If the proposed first build depends on exporting, importing, or integrating with a system, list that dependency explicitly inside "assumptions" AND ask whether it is supported inside "questions".
- Use hedged wording (for example, "could reduce", "could help catch", "may save effort") instead of definitive claims like "eliminates", "guarantees", or "solves" when describing untested benefits.
- List EVERY inferred fact or unconfirmed workflow detail inside "assumptions".
- When the main pain is manually collecting data from several apps, "first_build" must address collection, not only storage. Consider a reporting dashboard or connector before proposing another manual spreadsheet. Never claim a connection already exists: list that dependency inside "assumptions" AND ask whether the tools support it inside "questions".
- Never call the person submitting the problem "the reviewer" or "a reviewer". Use "you" or "your team".
- "first_build" should be the smallest useful draft fix for you or your team to review. It may be a non-AI fix (template, checklist, shared tracker, spreadsheet formula, or simple rule) when AI is unnecessary.
"""


class TriageError(RuntimeError):
    """Plain, user-safe error raised when triage cannot produce a valid result."""


ModelCaller = Callable[[str, str, str, int], str]


def _read_secret(name: str) -> str | None:
    """Read a config value from Streamlit secrets first, then environment variables."""
    try:
        import streamlit as st

        value = st.secrets.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    except Exception:
        # Outside Streamlit or when .streamlit/secrets.toml is absent, fall back to env.
        pass

    env_value = os.environ.get(name)
    if env_value is not None and env_value.strip():
        return env_value.strip()
    return None


def get_config() -> tuple[str, str]:
    """Return (api_key, model_name) without ever printing or embedding the key."""
    api_key = _read_secret("GEMINI_API_KEY")
    if not api_key:
        raise TriageError(
            "GEMINI_API_KEY is missing. Add it to .streamlit/secrets.toml or environment variables."
        )
    model_name = _read_secret("MODEL_NAME") or DEFAULT_MODEL_NAME
    return api_key, model_name


def call_gemini(
    prompt: str,
    api_key: str,
    model_name: str,
    timeout_seconds: int = REQUEST_TIMEOUT_SECONDS,
) -> str:
    """Call Gemini once with JSON response mode and an explicit HTTP timeout."""
    timeout_ms = max(1, int(timeout_seconds * 1000))
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=timeout_ms),
    )
    response: Any = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            temperature=0.2,
            max_output_tokens=MAX_OUTPUT_TOKENS,
        ),
    )
    text = getattr(response, "text", None)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Model returned an empty response.")
    return text.strip()


def _build_retry_prompt(problem: str, error_detail: str) -> str:
    return (
        f"Original problem:\n{problem}\n\n"
        "Your previous response did not satisfy the required JSON schema. "
        f"Validation error: {error_detail}\n"
        "Return ONLY valid JSON matching the exact schema, with no extra keys, "
        "no markdown fences, and no invented savings, costs, or timelines."
    )


def _extract_status_code(exc: Exception) -> int | None:
    """Return a known HTTP status code without exposing raw error text."""
    for attr in ("code", "status_code"):
        raw_code = getattr(exc, attr, None)
        if isinstance(raw_code, int) and not isinstance(raw_code, bool):
            return raw_code

    text = f"{type(exc).__name__} {exc}".lower()
    if "api_key_invalid" in text or "api key not valid" in text or "unauthenticated" in text:
        return 401
    if "permission_denied" in text:
        return 403
    if "not_found" in text or "model not found" in text:
        return 404
    if "resource_exhausted" in text or "rate limit" in text or "quota" in text:
        return 429
    if "unavailable" in text or "overloaded" in text:
        return 503
    if "invalid_argument" in text:
        return 400

    match = re.search(r"\b(400|401|403|404|429|503)\b", text)
    if match:
        return int(match.group(1))
    return None


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    text = f"{type(exc).__name__} {exc}".lower()
    return "timeout" in text or "timed out" in text or "deadline_exceeded" in text


def _is_retryable_call_error(exc: Exception, status_code: int | None) -> bool:
    """Retry only 503 and timeout errors; fail immediately on 400/401/403/404/429."""
    if status_code in (400, 401, 403, 404, 429):
        return False
    if status_code == 503 or _is_timeout_error(exc):
        return True
    return False


def _classify_call_error(exc: Exception, status_code: int | None = None) -> str:
    """Map an API/network exception to a plain, secret-free user error message."""
    code = status_code if status_code is not None else _extract_status_code(exc)

    if code == 400:
        return "The request was rejected by the Gemini API (400). Check the input or model configuration."
    if code in (401, 403):
        return "The server's Gemini API key was rejected (401/403). Check GEMINI_API_KEY in deployment secrets."
    if code == 404:
        return "The configured Gemini model was not found (404). Check MODEL_NAME in deployment secrets."
    if code == 429:
        return "The Gemini API rate limit or quota was reached (429). Please try again later."
    if code == 503:
        return "The Gemini model is temporarily overloaded (503). Please try again in a moment."
    if _is_timeout_error(exc):
        return "The model request timed out after retrying once. Please try again."
    return "The model request failed. Please try again."


def run_triage_with_raw(
    problem: str,
    *,
    model_caller: ModelCaller | None = None,
    api_key: str | None = None,
    model_name: str | None = None,
    timeout_seconds: int = REQUEST_TIMEOUT_SECONDS,
) -> tuple[TriageResult, str | None, int]:
    """Run input check, optional model call with one retry, and Pydantic validation.

    Returns (validated_result, raw_model_text_or_None, attempts_used).
    Raises InputTooLongError if trimmed input exceeds MAX_PROBLEM_LEN.
    Raises TriageError if config is missing or attempts fail.
    """
    cleaned = normalize_problem(problem)
    if len(cleaned) < MIN_PROBLEM_LEN:
        return short_input_needs_info(), None, 0

    if model_caller is None:
        cfg_key, cfg_model = get_config()
        resolved_key = api_key or cfg_key
        resolved_model = model_name or cfg_model
        caller: ModelCaller = call_gemini
    else:
        resolved_key = api_key or "mock-key"
        resolved_model = model_name or DEFAULT_MODEL_NAME
        caller = model_caller

    prompt = f"Business problem:\n{cleaned}"
    last_validation_note: str | None = None
    last_call_error: Exception | None = None
    last_status_code: int | None = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            raw_text = caller(prompt, resolved_key, resolved_model, timeout_seconds)
            parsed = TriageResult.model_validate_json(raw_text)
            return parsed, raw_text, attempt
        except ValidationError as exc:
            last_validation_note = "; ".join(
                f"{'.'.join(str(p) for p in err['loc']) or 'root'}: {err['msg']}"
                for err in exc.errors()[:4]
            )
            last_call_error = None
            last_status_code = None
            prompt = _build_retry_prompt(cleaned, last_validation_note)
        except Exception as exc:
            status_code = _extract_status_code(exc)
            retryable = _is_retryable_call_error(exc, status_code)
            logger.warning(
                "Gemini call failed: exc_type=%s status_code=%s",
                type(exc).__name__,
                status_code if status_code is not None else "unknown",
            )
            last_validation_note = "call_failed"
            last_call_error = exc
            last_status_code = status_code
            if not retryable:
                break
            prompt = f"Business problem:\n{cleaned}"
            if attempt < MAX_ATTEMPTS:
                time.sleep(RETRY_BACKOFF_SECONDS)

    if last_validation_note == "call_failed":
        if last_call_error is not None:
            raise TriageError(_classify_call_error(last_call_error, last_status_code))
        raise TriageError("The model request failed. Please try again.")
    raise TriageError(
        "The model returned invalid output after retrying once. Please try again."
    )


def run_triage(
    problem: str,
    *,
    model_caller: ModelCaller | None = None,
    api_key: str | None = None,
    model_name: str | None = None,
    timeout_seconds: int = REQUEST_TIMEOUT_SECONDS,
) -> TriageResult:
    """Convenience wrapper returning only the validated TriageResult."""
    result, _, _ = run_triage_with_raw(
        problem,
        model_caller=model_caller,
        api_key=api_key,
        model_name=model_name,
        timeout_seconds=timeout_seconds,
    )
    return result
