from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Problem
from app.schemas import ProblemDetail, ProblemSummary, SampleTestCase

router = APIRouter(prefix="/api/v1/problems", tags=["problems"])


@router.get("", response_model=list[ProblemSummary])
def list_problems(db: Session = Depends(get_db)) -> list[ProblemSummary]:
    problems = db.scalars(select(Problem).order_by(Problem.id)).all()
    return [
        ProblemSummary(
            slug=p.slug,
            title=p.title,
            difficulty=p.difficulty,
            time_limit_ms=p.time_limit_ms,
            memory_limit_mb=p.memory_limit_mb,
        )
        for p in problems
    ]


@router.get("/{slug}", response_model=ProblemDetail)
def get_problem(slug: str, db: Session = Depends(get_db)) -> ProblemDetail:
    problem = db.scalar(select(Problem).where(Problem.slug == slug))
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    samples = [tc for tc in problem.test_cases if tc.is_sample]
    return ProblemDetail(
        slug=problem.slug,
        title=problem.title,
        difficulty=problem.difficulty,
        time_limit_ms=problem.time_limit_ms,
        memory_limit_mb=problem.memory_limit_mb,
        description=problem.description,
        sample_test_cases=[
            SampleTestCase(input=tc.input, expected_output=tc.expected_output) for tc in samples
        ],
        total_test_cases=len(problem.test_cases),
    )
