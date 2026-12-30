"""PostgreSQL-backed job queue using SELECT ... FOR UPDATE SKIP LOCKED.

Why Postgres instead of an in-memory queue?
  - API and workers can run in separate processes/containers and even on different hosts.
  - Job enqueue (INSERT submission) is transactional and durable — a crash never loses a queued job.
  - `FOR UPDATE SKIP LOCKED` lets N worker threads/processes atomically claim DIFFERENT jobs without
    blocking each other on locked rows and without any two workers claiming the SAME job.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from app.database import SessionLocal
from app.models import Submission


def claim_next_submission(worker_id: str) -> int | None:
    """Atomically claim the oldest QUEUED submission for this worker. Returns submission ID or None.

    Single short transaction: locks ONE unlocked QUEUED row via SKIP LOCKED, marks it RUNNING,
    increments execution_count, and commits so the row lock is released immediately.
    """
    with SessionLocal() as session:
        row_id = session.scalar(
            text(
                """
                SELECT id FROM submissions
                WHERE status = 'QUEUED'
                ORDER BY id
                FOR UPDATE SKIP LOCKED
                LIMIT 1
                """
            )
        )
        if row_id is None:
            session.rollback()
            return None

        submission = session.get(Submission, row_id)
        submission.status = "RUNNING"
        submission.worker_id = worker_id
        submission.started_at = datetime.now(timezone.utc)
        submission.execution_count += 1
        session.commit()
        return row_id


def recover_stale_jobs(stale_after_sec: float = 120.0) -> int:
    """Requeue submissions stuck in RUNNING for longer than stale_after_sec (crash recovery).

    Uses an age threshold instead of requeuing ALL RUNNING rows so one worker's startup
    never steals/requeues another live worker's in-flight job.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_after_sec)
    with SessionLocal() as session:
        count = (
            session.query(Submission)
            .filter(Submission.status == "RUNNING", Submission.started_at < cutoff)
            .update({"status": "QUEUED", "worker_id": None})
        )
        session.commit()
        return count
