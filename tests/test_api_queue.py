import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import SessionLocal
from app.models import Submission
from app.queue import claim_next_submission, recover_stale_jobs
from app.worker import run_pool


def test_list_problems_and_hidden_cases_protected(client: TestClient):
    resp = client.get("/api/v1/problems")
    assert resp.status_code == 200
    slugs = [p["slug"] for p in resp.json()]
    assert slugs == ["a-plus-b", "valid-palindrome", "max-subarray", "fibonacci"]

    detail = client.get("/api/v1/problems/max-subarray")
    assert detail.status_code == 200
    body = detail.json()
    assert body["total_test_cases"] == 5
    assert len(body["sample_test_cases"]) == 2
    assert "200000" not in str(body["sample_test_cases"])  # hidden stress test not leaked

    assert client.get("/api/v1/problems/nope").status_code == 404


def test_submission_validation(client: TestClient):
    r404 = client.post("/api/v1/submissions", json={"problem_slug": "missing", "code": "print(1)"})
    assert r404.status_code == 404

    r422 = client.post(
        "/api/v1/submissions",
        json={"problem_slug": "a-plus-b", "language": "brainfuck", "code": "print(1)"},
    )
    assert r422.status_code == 422

    rbig = client.post(
        "/api/v1/submissions",
        json={"problem_slug": "a-plus-b", "code": "#" + "x" * 70_000},
    )
    assert rbig.status_code in (413, 422)


def test_skip_locked_queue_never_double_claims(client: TestClient):
    """8 threads race to claim 40 queued jobs from Postgres simultaneously.

    Verifies atomicity: every job is claimed exactly once, by exactly one worker, execution_count=1.
    """
    with SessionLocal() as s:
        problem_id = s.scalar(text("SELECT id FROM problems WHERE slug = 'a-plus-b'"))
        for i in range(40):
            s.add(Submission(problem_id=problem_id, code="print(5)", status="QUEUED"))
        s.commit()

    claimed: list[tuple[int, str]] = []
    lock = threading.Lock()

    def worker( wid: str):
        while True:
            sid = claim_next_submission(wid)
            if sid is None:
                return
            with lock:
                claimed.append((sid, wid))

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, [f"w{i}" for i in range(8)]))

    ids = [sid for sid, _ in claimed]
    assert len(ids) == 40
    assert len(set(ids)) == 40  # zero duplicates

    with SessionLocal() as s:
        counts = s.execute(text("SELECT execution_count FROM submissions")).scalars().all()
        statuses = s.execute(text("SELECT status FROM submissions")).scalars().all()
    assert set(counts) == {1}
    assert set(statuses) == {"RUNNING"}


def test_stale_recovery_only_requeues_old_jobs(client: TestClient):
    sid = client.post(
        "/api/v1/submissions", json={"problem_slug": "a-plus-b", "code": "print(5)"}
    ).json()["id"]

    # Recently claimed RUNNING job must NOT be requeued by another worker's startup
    claim_next_submission("live-worker")
    assert recover_stale_jobs(stale_after_sec=120) == 0

    # Simulate a crashed worker from 5 minutes ago
    with SessionLocal() as s:
        s.execute(
            text("UPDATE submissions SET started_at = now() - interval '5 minutes' WHERE id = :id"),
            {"id": sid},
        )
        s.commit()
    assert recover_stale_jobs(stale_after_sec=120) == 1


def test_end_to_end_async_judge_via_worker_pool(client: TestClient):
    cases = [
        ("a-plus-b", "a, b = map(int, input().split())\nprint(a + b)\n", "AC"),
        ("valid-palindrome", "s = input().strip()\nprint('YES' if s == s[::-1] else 'NO')\n", "AC"),
        ("fibonacci", "n = int(input())\na, b = 0, 1\nfor _ in range(n): a, b = b, a + b\nprint(a)\n", "AC"),
        ("a-plus-b", "print(123456)\n", "WA"),
        ("a-plus-b", "import sys\nsys.exit(3)\n", "RE"),
    ]
    ids = []
    for slug, code, _ in cases:
        resp = client.post("/api/v1/submissions", json={"problem_slug": slug, "code": code})
        assert resp.status_code == 202
        assert resp.json()["status"] == "QUEUED"
        ids.append(resp.json()["id"])

    stop = threading.Event()
    pool_thread = threading.Thread(target=run_pool, kwargs={"pool_size": 3, "stop_event": stop}, daemon=True)
    pool_thread.start()

    deadline = time.monotonic() + 60
    verdicts = {}
    try:
        while time.monotonic() < deadline:
            verdicts = {}
            for sid in ids:
                body = client.get(f"/api/v1/submissions/{sid}").json()
                if body["status"] == "COMPLETED":
                    verdicts[sid] = body["verdict"]
            if len(verdicts) == len(ids):
                break
            time.sleep(0.3)
    finally:
        stop.set()
        pool_thread.join(timeout=15)

    for sid, (_, _, expected_verdict) in zip(ids, cases):
        assert verdicts.get(sid) == expected_verdict
    for sid in ids:
        body = client.get(f"/api/v1/submissions/{sid}").json()
        assert body["execution_count"] == 1  # executed exactly once, never double-claimed
    assert client.get("/api/v1/submissions/999999").status_code == 404
