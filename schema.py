"""Pydantic schema and input checks for the First-Build Triage Tool."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MIN_PROBLEM_LEN = 50
MAX_PROBLEM_LEN = 1500

FIXED_SHORT_INPUT_QUESTIONS: tuple[str, str, str] = (
    "What exact task repeats today, and who performs it step by step?",
    "Where does the work get stuck or need repeated manual checking?",
    "What tool, sheet, or inbox holds the inputs and final output today?",
)


class InputTooLongError(ValueError):
    """Raised when the trimmed problem exceeds MAX_PROBLEM_LEN characters."""


class ScoreItem(BaseModel):
    """Single scoring dimension from 1 (low) to 5 (high) with a short reason."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    score: int = Field(ge=1, le=5)
    reason: str = Field(min_length=1)


class Scores(BaseModel):
    """Five-dimension readiness scorecard for a proposed first build."""

    model_config = ConfigDict(extra="forbid")

    value: ScoreItem
    feasibility: ScoreItem
    data: ScoreItem
    adoption: ScoreItem
    speed: ScoreItem


class TriageResult(BaseModel):
    """Validated triage recommendation returned by the tool."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Literal["ok", "needs_info"]
    steps: list[str]
    bottleneck: str | None = None
    first_build: str | None = None
    scores: Scores | None = None
    assumptions: list[str] = Field(default_factory=list)
    questions: list[str] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def check_cross_field_rules(self) -> TriageResult:
        if any(not step for step in self.steps):
            raise ValueError("steps entries must be non-empty strings.")
        if any(not assumption for assumption in self.assumptions):
            raise ValueError("assumptions entries must be non-empty strings.")
        if any(not question for question in self.questions):
            raise ValueError("questions entries must be non-empty strings.")

        if self.status == "ok":
            if not (3 <= len(self.steps) <= 7):
                raise ValueError("steps must contain between 3 and 7 items when status is 'ok'.")
            if not self.bottleneck:
                raise ValueError("bottleneck is required when status is 'ok'.")
            if not self.first_build:
                raise ValueError("first_build is required when status is 'ok'.")
            if self.scores is None:
                raise ValueError("scores is required when status is 'ok'.")
        else:
            if self.steps:
                raise ValueError("steps must be empty when status is 'needs_info'.")
            if self.bottleneck is not None:
                raise ValueError("bottleneck must be null when status is 'needs_info'.")
            if self.first_build is not None:
                raise ValueError("first_build must be null when status is 'needs_info'.")
            if self.scores is not None:
                raise ValueError("scores must be null when status is 'needs_info'.")

        return self


def normalize_problem(problem: str) -> str:
    """Trim whitespace and enforce the maximum input length."""
    cleaned = problem.strip()
    if len(cleaned) > MAX_PROBLEM_LEN:
        raise InputTooLongError(
            f"Input is {len(cleaned)} characters after trimming. "
            f"Please shorten it to {MAX_PROBLEM_LEN} characters or fewer."
        )
    return cleaned


def short_input_needs_info() -> TriageResult:
    """Deterministic response for inputs shorter than MIN_PROBLEM_LEN."""
    return TriageResult(
        status="needs_info",
        steps=[],
        bottleneck=None,
        first_build=None,
        scores=None,
        assumptions=[],
        questions=list(FIXED_SHORT_INPUT_QUESTIONS),
    )
