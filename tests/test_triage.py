"""Unit tests for input checks, Pydantic schema rules, examples, and retry logic."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import check_and_record_quota  # noqa: E402
from schema import (  # noqa: E402
    FIXED_SHORT_INPUT_QUESTIONS,
    MAX_PROBLEM_LEN,
    InputTooLongError,
    TriageResult,
    normalize_problem,
)
from triage import (  # noqa: E402
    DEFAULT_MODEL_NAME,
    MAX_OUTPUT_TOKENS,
    RETRY_BACKOFF_SECONDS,
    TriageError,
    _classify_call_error,
    call_gemini,
    get_config,
    run_triage,
)

VALID_PROBLEM = (
    "Every Friday our operations assistant downloads three vendor spreadsheets, "
    "merges them by hand, checks for missing prices, and emails a summary sheet "
    "to the purchasing lead for approval."
)

VALID_OK_PAYLOAD = {
    "status": "ok",
    "steps": [
        "Download three vendor spreadsheets each Friday.",
        "Merge the three files manually into one sheet.",
        "Scan rows for missing prices.",
        "Email the summary sheet to the purchasing lead.",
    ],
    "bottleneck": "Manual merging and price checking across three separate spreadsheets.",
    "first_build": "Non-AI fix: use one Excel workbook with Power Query or lookup formulas and conditional formatting for blank prices.",
    "scores": {
        "value": {"score": 4, "reason": "Removes repeated manual spreadsheet merging."},
        "feasibility": {"score": 5, "reason": "Standard spreadsheet features cover this directly."},
        "data": {"score": 4, "reason": "Vendor inputs already arrive in spreadsheets."},
        "adoption": {"score": 4, "reason": "Uses the same spreadsheet workflow the team knows."},
        "speed": {"score": 4, "reason": "No new integrations needed for a first draft."},
    },
    "assumptions": ["All three vendor sheets share a common item identifier."],
    "questions": [
        "Do the three vendor sheets share one consistent SKU column?",
        "How often do vendor column headers change?",
        "Who owns fixing missing prices before purchasing approves?",
    ],
}

VALID_NEEDS_INFO_PAYLOAD = {
    "status": "needs_info",
    "steps": [],
    "bottleneck": None,
    "first_build": None,
    "scores": None,
    "assumptions": [],
    "questions": [
        "Which exact task repeats and who performs it?",
        "Where does the handoff stall or require rework?",
        "Which tools or files hold the inputs today?",
    ],
}


def test_short_input_returns_needs_info_without_model_call() -> None:
    calls: list[str] = []

    def fake_model(prompt: str, api_key: str, model_name: str, timeout: int) -> str:
        calls.append(prompt)
        return json.dumps(VALID_OK_PAYLOAD)

    result = run_triage("   our work is slow   ", model_caller=fake_model)

    assert calls == []
    assert result.status == "needs_info"
    assert result.steps == []
    assert result.bottleneck is None
    assert result.first_build is None
    assert result.scores is None
    assert result.questions == list(FIXED_SHORT_INPUT_QUESTIONS)


def test_input_at_max_length_is_allowed() -> None:
    text = "a" * MAX_PROBLEM_LEN
    assert normalize_problem(f"  {text}  ") == text


def test_input_over_max_length_raises_without_model_call() -> None:
    calls: list[str] = []

    def fake_model(prompt: str, api_key: str, model_name: str, timeout: int) -> str:
        calls.append(prompt)
        return json.dumps(VALID_OK_PAYLOAD)

    with pytest.raises(InputTooLongError):
        run_triage("x" * (MAX_PROBLEM_LEN + 1), model_caller=fake_model)

    assert calls == []


def test_valid_ok_response_parses() -> None:
    result = run_triage(
        VALID_PROBLEM,
        model_caller=lambda *_: json.dumps(VALID_OK_PAYLOAD),
    )
    assert result.status == "ok"
    assert len(result.steps) == 4
    assert len(result.questions) == 3
    assert result.scores is not None
    assert result.scores.feasibility.score == 5


def test_valid_needs_info_from_model_parses() -> None:
    result = run_triage(
        VALID_PROBLEM,
        model_caller=lambda *_: json.dumps(VALID_NEEDS_INFO_PAYLOAD),
    )
    assert result.status == "needs_info"
    assert result.steps == []
    assert result.scores is None
    assert len(result.questions) == 3


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.update(steps=["one", "two"]),  # fewer than 3 steps
        lambda d: d.update(steps=[f"s{i}" for i in range(8)]),  # more than 7 steps
        lambda d: d.update(bottleneck=None),
        lambda d: d.update(first_build=None),
        lambda d: d.update(scores=None),
        lambda d: d.update(questions=["q1", "q2"]),  # must be 3
        lambda d: d.update(questions=["q1", "q2", "q3", "q4"]),  # must be 3
        lambda d: d.update(extra_field="nope"),  # extra forbidden
        lambda d: d["scores"]["value"].update(score=6),  # out of range
        lambda d: d["scores"]["value"].update(score=0),  # out of range
    ],
)
def test_ok_cross_field_validation_rejects_bad_payloads(mutator) -> None:
    bad = json.loads(json.dumps(VALID_OK_PAYLOAD))
    mutator(bad)
    with pytest.raises(ValidationError):
        TriageResult.model_validate(bad)


@pytest.mark.parametrize(
    "field,value",
    [
        ("steps", ["unexpected step"]),
        ("bottleneck", "should be null"),
        ("first_build", "should be null"),
        ("scores", VALID_OK_PAYLOAD["scores"]),
    ],
)
def test_needs_info_rejects_populated_ok_fields(field: str, value: object) -> None:
    bad = json.loads(json.dumps(VALID_NEEDS_INFO_PAYLOAD))
    bad[field] = value
    with pytest.raises(ValidationError):
        TriageResult.model_validate(bad)


def test_retry_once_recovers_from_invalid_json() -> None:
    prompts: list[str] = []
    responses = iter(["not valid json", json.dumps(VALID_OK_PAYLOAD)])

    def fake_model(prompt: str, api_key: str, model_name: str, timeout: int) -> str:
        prompts.append(prompt)
        return next(responses)

    result = run_triage(VALID_PROBLEM, model_caller=fake_model)

    assert len(prompts) == 2
    assert "Validation error" in prompts[1]
    assert result.status == "ok"


def test_retry_once_recovers_from_model_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("triage.time.sleep", sleeps.append)
    attempts = 0

    def fake_model(prompt: str, api_key: str, model_name: str, timeout: int) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError("simulated timeout")
        return json.dumps(VALID_OK_PAYLOAD)

    result = run_triage(VALID_PROBLEM, model_caller=fake_model)

    assert attempts == 2
    assert sleeps == [RETRY_BACKOFF_SECONDS]
    assert result.status == "ok"


def test_two_invalid_outputs_raise_plain_triage_error() -> None:
    attempts = 0

    def fake_model(prompt: str, api_key: str, model_name: str, timeout: int) -> str:
        nonlocal attempts
        attempts += 1
        return '{"status": "ok"}'

    with pytest.raises(TriageError, match="invalid output after retrying once"):
        run_triage(VALID_PROBLEM, model_caller=fake_model)

    assert attempts == 2


def test_two_call_failures_raise_plain_triage_error_without_secret(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("triage.time.sleep", sleeps.append)
    secret_value = "super-secret-value-never-show"
    attempts = 0

    def fake_model(prompt: str, api_key: str, model_name: str, timeout: int) -> str:
        nonlocal attempts
        attempts += 1
        raise TimeoutError(f"boom {secret_value} header=Authorization:Bearer")

    with caplog.at_level("WARNING", logger="triage"):
        with pytest.raises(TriageError, match="timed out after retrying once") as exc_info:
            run_triage(VALID_PROBLEM, model_caller=fake_model, api_key=secret_value)

    assert attempts == 2
    assert sleeps == [RETRY_BACKOFF_SECONDS]
    assert secret_value not in str(exc_info.value)
    assert secret_value not in caplog.text
    assert "Authorization" not in caplog.text
    assert VALID_PROBLEM not in caplog.text
    assert "exc_type=TimeoutError" in caplog.text
    assert "status_code=unknown" in caplog.text


def test_examples_json_matches_schema_and_bounds() -> None:
    examples_file = ROOT / "examples.json"
    data = json.loads(examples_file.read_text(encoding="utf-8"))

    assert len(data) == 3
    for item in data:
        assert item["id"]
        assert item["title"]
        cleaned = normalize_problem(item["problem"])
        assert len(cleaned) >= 50
        validated = TriageResult.model_validate(item["result"])
        assert len(validated.questions) == 3


def test_get_config_reads_env_and_defaults_model(monkeypatch: pytest.MonkeyPatch) -> None:
    import streamlit as st

    monkeypatch.setattr(st, "secrets", {})
    monkeypatch.setenv("GEMINI_API_KEY", "test-placeholder-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    key, model = get_config()
    assert key == "test-placeholder-key"
    assert model == DEFAULT_MODEL_NAME

    monkeypatch.setenv("MODEL_NAME", "custom-model-name")
    _, model = get_config()
    assert model == "custom-model-name"


def test_quota_allows_then_blocks_cooldown_session_and_global_hour() -> None:
    timestamps: list[float] = []

    allowed, msg = check_and_record_quota(
        session_calls=0,
        last_call_ts=None,
        global_timestamps=timestamps,
        now=100.0,
        max_session_calls=2,
        cooldown_seconds=10,
        max_global_calls_per_hour=2,
    )
    assert allowed is True and msg is None
    assert timestamps == [100.0]

    # Cooldown block
    allowed, msg = check_and_record_quota(
        session_calls=1,
        last_call_ts=100.0,
        global_timestamps=timestamps,
        now=104.0,
        max_session_calls=2,
        cooldown_seconds=10,
        max_global_calls_per_hour=2,
    )
    assert allowed is False and msg is not None and "wait 6 seconds" in msg
    assert timestamps == [100.0]

    # Session cap block
    allowed, msg = check_and_record_quota(
        session_calls=2,
        last_call_ts=100.0,
        global_timestamps=timestamps,
        now=200.0,
        max_session_calls=2,
        cooldown_seconds=10,
        max_global_calls_per_hour=2,
    )
    assert allowed is False and msg is not None and "2 live-call limit" in msg

    # Global hourly cap block (fresh session)
    timestamps[:] = [100.0, 200.0]
    allowed, msg = check_and_record_quota(
        session_calls=0,
        last_call_ts=None,
        global_timestamps=timestamps,
        now=300.0,
        max_session_calls=5,
        cooldown_seconds=10,
        max_global_calls_per_hour=2,
    )
    assert allowed is False and msg is not None and "2/hour" in msg

    # Old timestamps expire after 1 hour
    allowed, msg = check_and_record_quota(
        session_calls=0,
        last_call_ts=None,
        global_timestamps=timestamps,
        now=3801.0,
        max_session_calls=5,
        cooldown_seconds=10,
        max_global_calls_per_hour=2,
    )
    assert allowed is True and msg is None
    assert timestamps == [3801.0]


def test_call_gemini_sets_max_output_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeModels:
        def generate_content(self, **kwargs):
            captured.update(kwargs)

            class Resp:
                text = json.dumps(VALID_OK_PAYLOAD)

            return Resp()

    class FakeClient:
        def __init__(self, **kwargs):
            self.models = FakeModels()

    monkeypatch.setattr("triage.genai.Client", FakeClient)
    out = call_gemini("hello", "fake-key", DEFAULT_MODEL_NAME)
    assert out
    assert captured["config"].max_output_tokens == MAX_OUTPUT_TOKENS


@pytest.mark.parametrize(
    "status_code,exc_text,expected_attempts,expected_fragment",
    [
        (400, "INVALID_ARGUMENT bad request secret-xyz header-abc", 1, "400"),
        (401, "UNAUTHENTICATED API_KEY_INVALID secret-xyz header-abc", 1, "401/403"),
        (403, "PERMISSION_DENIED secret-xyz header-abc", 1, "401/403"),
        (404, "NOT_FOUND model not found secret-xyz header-abc", 1, "404"),
        (429, "RESOURCE_EXHAUSTED quota exceeded secret-xyz header-abc", 1, "429"),
        (503, "UNAVAILABLE overloaded secret-xyz header-abc", 2, "503"),
        (None, "TimeoutError deadline exceeded secret-xyz header-abc", 2, "timed out"),
    ],
)
def test_retry_policy_and_safe_logging_by_error_category(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status_code: int | None,
    exc_text: str,
    expected_attempts: int,
    expected_fragment: str,
) -> None:
    class FakeAPIError(RuntimeError):
        pass

    sleeps: list[float] = []
    monkeypatch.setattr("triage.time.sleep", sleeps.append)
    attempts = 0

    def fake_model(prompt: str, api_key: str, model_name: str, timeout: int) -> str:
        nonlocal attempts
        attempts += 1
        err = TimeoutError(exc_text) if status_code is None else FakeAPIError(exc_text)
        if status_code is not None:
            err.code = status_code  # type: ignore[attr-defined]
        raise err

    with caplog.at_level("WARNING", logger="triage"):
        with pytest.raises(TriageError, match=expected_fragment) as exc_info:
            run_triage(VALID_PROBLEM, model_caller=fake_model, api_key="secret-xyz")

    assert attempts == expected_attempts
    expected_sleeps = [RETRY_BACKOFF_SECONDS] if expected_attempts == 2 else []
    assert sleeps == expected_sleeps
    assert "secret-xyz" not in str(exc_info.value)
    assert "secret-xyz" not in caplog.text
    assert "header-abc" not in caplog.text
    assert VALID_PROBLEM not in caplog.text
    expected_code_log = str(status_code) if status_code is not None else "unknown"
    assert f"status_code={expected_code_log}" in caplog.text
    expected_type = "TimeoutError" if status_code is None else "FakeAPIError"
    assert f"exc_type={expected_type}" in caplog.text


@pytest.mark.parametrize(
    "exc,expected_fragment",
    [
        (TimeoutError("deadline"), "timed out"),
        (RuntimeError("400 INVALID_ARGUMENT secret-xyz"), "400"),
        (RuntimeError("401 UNAUTHENTICATED secret-xyz"), "401/403"),
        (RuntimeError("403 PERMISSION_DENIED API_KEY_INVALID secret-xyz"), "401/403"),
        (RuntimeError("404 NOT_FOUND model not found"), "404"),
        (RuntimeError("429 RESOURCE_EXHAUSTED quota exceeded"), "429"),
        (RuntimeError("503 UNAVAILABLE overloaded"), "503"),
        (RuntimeError("unknown boom secret-xyz"), "failed"),
    ],
)
def test_classify_call_error_returns_safe_plain_message(
    exc: Exception, expected_fragment: str
) -> None:
    msg = _classify_call_error(exc)
    assert expected_fragment in msg
    assert "secret-xyz" not in msg
