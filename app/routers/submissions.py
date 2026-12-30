from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Problem, Submission
from app.schemas import SubmissionCreate, SubmissionResponse

router = APIRouter(prefix="/api/v1/submissions", tags=["submissions"])


def _to_response(sub: Submission) -> SubmissionResponse:
    return SubmissionResponse(
        id=sub.id,
        problem_slug=sub.problem.slug,
        language=sub.language,
        status=sub.status,
        verdict=sub.verdict,
        passed_count=sub.passed_count,
        total_count=sub.total_count,
        runtime_ms=sub.runtime_ms,
        results=sub.results or [],
        worker_id=sub.worker_id,
        execution_count=sub.execution_count,
        created_at=sub.created_at,
        started_at=sub.started_at,
        finished_at=sub.finished_at,
    )


@router.post("", response_model=SubmissionResponse, status_code=status.HTTP_202_ACCEPTED)
def create_submission(payload: SubmissionCreate, db: Session = Depends(get_db)) -> SubmissionResponse:
    if len(payload.code.encode("utf-8")) > settings.max_code_bytes:
        raise HTTPException(status_code=413, detail="Source code exceeds maximum allowed size")

    problem = db.scalar(select(Problem).where(Problem.slug == payload.problem_slug))
    if problem is None:
        raise HTTPException(status_code=404, detail=f"Problem '{payload.problem_slug}' not found")

    sub = Submission(
        problem_id=problem.id,
        language=payload.language,
        code=payload.code,
        status="QUEUED",
        total_count=len(problem.test_cases),
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return _to_response(sub)


@router.get("/{submission_id}", response_model=SubmissionResponse)
def get_submission(submission_id: int, db: Session = Depends(get_db)) -> SubmissionResponse:
    sub = db.get(Submission, submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="Submission not found")
    return _to_response(sub)
