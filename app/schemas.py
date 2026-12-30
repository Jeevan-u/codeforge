from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class SampleTestCase(BaseModel):
    input: str
    expected_output: str


class ProblemSummary(BaseModel):
    slug: str
    title: str
    difficulty: str
    time_limit_ms: int
    memory_limit_mb: int


class ProblemDetail(ProblemSummary):
    description: str
    sample_test_cases: list[SampleTestCase]
    total_test_cases: int  # count only; hidden test inputs are never exposed


class SubmissionCreate(BaseModel):
    problem_slug: str = Field(..., min_length=1, max_length=80)
    language: Literal["python"] = "python"
    code: str = Field(..., min_length=1, max_length=65_536)


class TestCaseResult(BaseModel):
    index: int
    verdict: str
    time_ms: float
    detail: str = ""


class SubmissionResponse(BaseModel):
    id: int
    problem_slug: str
    language: str
    status: str
    verdict: str | None
    passed_count: int
    total_count: int
    runtime_ms: float | None
    results: list[TestCaseResult]
    worker_id: str | None
    execution_count: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
