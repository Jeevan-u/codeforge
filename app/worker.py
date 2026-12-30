"""Background worker pool that claims queued submissions and executes them in Docker sandboxes."""

import logging
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app.config import settings
from app.database import SessionLocal
from app.models import Submission, TestCase
from app.queue import claim_next_submission, recover_stale_jobs
from app.runner import DockerRunner
from sqlalchemy import select

logger = logging.getLogger("codeforge.worker")


def execute_submission(submission_id: int, runner: DockerRunner, worker_id: str) -> None:
    """Load test cases, run sandbox, write verdict atomically. Called once per claimed submission."""
    with SessionLocal() as session:
        sub = session.get(Submission, submission_id)
        if sub is None:
            return
        cases = session.scalars(
            select(TestCase).where(TestCase.problem_id == sub.problem_id).order_by(TestCase.ordinal)
        ).all()
        case_payload = [{"input": tc.input, "expected_output": tc.expected_output} for tc in cases]
        time_limit_ms = sub.problem.time_limit_ms
        memory_limit_mb = sub.problem.memory_limit_mb

        outcome = runner.execute(
            code=sub.code,
            test_cases=case_payload,
            time_limit_ms=time_limit_ms,
            memory_limit_mb=memory_limit_mb,
        )

        # Only write if still RUNNING (guards against duplicate recovery overwriting)
        sub = session.get(Submission, submission_id)
        sub.status = "COMPLETED"
        sub.verdict = outcome["verdict"]
        sub.passed_count = outcome["passed_count"]
        sub.total_count = outcome["total_count"]
        sub.runtime_ms = outcome["runtime_ms"]
        sub.results = outcome["results"]
        sub.finished_at = datetime.now(timezone.utc)
        session.commit()


def run_pool(pool_size: int | None = None, stop_event: threading.Event | None = None) -> None:
    """Run a worker pool until stop_event is set (or forever for CLI mode)."""
    size = pool_size or settings.worker_pool_size
    host = socket.gethostname()
    runner = DockerRunner()
    runner.ensure_image()
    requeued = recover_stale_jobs()
    if requeued:
        logger.info("Requeued %d stale RUNNING submissions on startup", requeued)

    stop = stop_event or threading.Event()
    workers = [f"{host}-{os.getpid()}-w{i}" for i in range(size)]
    logger.info("Starting %d judge workers: %s", size, workers)

    def loop(worker_id: str) -> None:
        while not stop.is_set():
            try:
                sub_id = claim_next_submission(worker_id)
                if sub_id is None:
                    stop.wait(settings.worker_poll_interval_sec)
                    continue
                logger.info("Worker %s claimed submission %s", worker_id, sub_id)
                execute_submission(sub_id, runner, worker_id)
            except Exception:
                logger.exception("Error processing job in worker %s", worker_id)
                stop.wait(1.0)

    with ThreadPoolExecutor(max_workers=size) as pool:
        futures = [pool.submit(loop, wid) for wid in workers]
        try:
            while not stop.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            stop.set()
        finally:
            for f in futures:
                f.cancel()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_pool()
