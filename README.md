# CodeForge — Sandboxed Code Execution Engine (Mini Online Judge)

[![CI](https://github.com/Jeevan-u/codeforge/actions/workflows/ci.yml/badge.svg)](https://github.com/Jeevan-u/codeforge/actions/workflows/ci.yml)

A secure, asynchronous online judge that executes **untrusted user code inside isolated Docker containers**. Built with **FastAPI, PostgreSQL (`FOR UPDATE SKIP LOCKED`), Python Docker SDK, Docker Compose, and Pytest**.

## Measured Results

Measured locally on the full Docker Compose stack (`docs/BENCHMARKS.md` has full methodology and reproduction commands):

- **Worker scaling:** scaling judge workers from **4 → 8** lifted throughput on a hostile mixed workload (AC/WA/RE/TLE, with 20% infinite-loop TLE jobs) from **3.82 → 5.43 submissions/s (+42%)** and cut p95 turnaround latency from **9.24 s → 6.76 s (-27%)**.
- **Fast path:** judged **60 Accepted submissions (300 test-case runs in 60 fresh containers) at 8.56 submissions/s**.
- **Correctness under concurrency:** with 8 worker threads racing to claim 40 jobs and 80 jobs in end-to-end bursts, **every submission executed exactly once** (`execution_count = 1` for 100% of rows) and **40/40 verdicts matched expected outcomes**.
- **Sandbox containment proven by tests:** network exfiltration blocked, system filesystem read-only, fork bombs contained via PID limits, OOM bombs killed and reported as `MLE` using cgroup `memory.events`, infinite loops killed as `TLE`, and **zero leaked containers** after runs.
- **Test suite:** **13 automated tests** running real Docker sandboxes and Postgres concurrency races in ~6.5 s.

## Architecture

```mermaid
flowchart LR
    User[User / Client] -->|POST /api/v1/submissions| API[FastAPI API]
    API -->|INSERT status=QUEUED| PG[(PostgreSQL 16)]
    User -->|GET /api/v1/submissions/id| API
    API -->|poll status / verdict| PG

    subgraph WorkerPool[Worker Pool - N threads or M replicas]
        W1[Worker 1] -->|SELECT ... FOR UPDATE SKIP LOCKED| PG
        W2[Worker 2] -->|SELECT ... FOR UPDATE SKIP LOCKED| PG
    end

    W1 -->|Docker API over socket| D[Docker Daemon]
    W2 -->|Docker API over socket| D
    D --> C1[Ephemeral Sandbox Container 1<br/>network=none, 128MB, 0.5 CPU,<br/>pids=64, read-only rootfs]
    D --> C2[Ephemeral Sandbox Container 2]
    C1 -->|JSON verdict on stdout| W1
    W1 -->|UPDATE status=COMPLETED, verdict| PG
```

## Verdicts

| Verdict | Meaning |
|---|---|
| `AC` | Accepted — all sample and hidden test cases passed within limits |
| `WA` | Wrong Answer — output mismatch on a test case |
| `TLE` | Time Limit Exceeded — exceeded per-test wall time or hard container deadline |
| `MLE` | Memory Limit Exceeded — killed by cgroup OOM (`memory.events` `oom_kill` counter increased) |
| `RE` | Runtime Error — non-zero exit / uncaught exception (not OOM or timeout) |

## Sandbox Security Model (Defense in Depth)

Each submission runs in a **brand-new, disposable container** with no host filesystem mounts:

| Layer | Setting | Threat Mitigated |
|---|---|---|
| Network namespace isolation | `network_mode="none"` | Downloading payloads, exfiltrating data, scanning internal network |
| Memory + swap cap (cgroups) | `mem_limit` + `memswap_limit` (`128m` default, problem-configurable) | RAM exhaustion / swap thrashing of host |
| CPU cap | `nano_cpus=500_000_000` (0.5 core) | CPU starvation of other users and the host |
| PID limit | `pids_limit=64` | Fork bombs (`while True: os.fork()`) crashing host process table |
| Read-only rootfs | `read_only=True` | Modifying system binaries or tampering with container runtime |
| Bounded writable `/tmp` | `tmpfs: rw,noexec,nosuid,size=16m` | Disk-filling attacks; `noexec` blocks executing dropped binaries from `/tmp` |
| Non-root user | `user="65534:65534"` (`nobody`) | Root-level filesystem writes even inside container |
| Linux capabilities dropped | `cap_drop=["ALL"]` + `security_opt=["no-new-privileges:true"]` | `setuid` escalation, raw sockets, ptrace, mount operations |
| Two-level timeout kill | Per-test `subprocess` timeout + `os.killpg(SIGKILL)` on process group + host-side `container.kill()` hard deadline | Hung loops, child processes ignoring SIGTERM, escaping timeout via child processes |
| Exact OOM detection | Reading `/sys/fs/cgroup/memory.events` `oom_kill` counter delta around each test | Distinguishing a real memory-limit kill (`MLE`) from user code calling `os.kill(os.getpid(), 9)` (`RE`) |
| Payload delivery without host mounts | Code + tests are `zlib`-compressed, base64-encoded, split into 64 KiB `argv` chunks, written to `/tmp` by an in-container bootstrap | Zero host bind mounts; also works identically when the worker itself runs in Docker (no sibling-container bind path bugs) |

### Problem I/O Model & Hidden Tests
- Problems define `input` (stdin) and `expected_output` (stdout, whitespace-normalized per line).
- Seeded problems (`a-plus-b`, `valid-palindrome`, `max-subarray`, `fibonacci`) include **public sample test cases** and **hidden test cases**.
- `GET /api/v1/problems/{slug}` returns only `is_sample = true` cases plus `total_test_cases` — **hidden test inputs are never sent to clients** (tested explicitly in `tests/test_api_queue.py`).
- Inside the sandbox, the harness loads `cases.json` into parent-process memory and **immediately deletes `cases.json` from `/tmp` (`os.unlink`)** before spawning any user-code subprocess. Submissions receive only each case's `input` via stdin; `expected_output` lives only in the parent harness's memory (user code cannot read it off tmpfs, and `ptrace` is blocked by Docker's default seccomp profile plus `cap_drop=["ALL"]`).
- Fail-fast judging: execution stops on the first non-AC test to save compute.

## Why `FOR UPDATE SKIP LOCKED` for the Job Queue?

Instead of adding Redis/RabbitMQ just to hold job IDs, jobs live in the same PostgreSQL database as submissions:
1. **Transactional enqueue:** `POST /api/v1/submissions` commits the row with `status='QUEUED'`. It cannot get lost between a Redis push and a DB write.
2. **Atomic, non-blocking claim:** workers run:
   ```sql
   SELECT id FROM submissions
   WHERE status = 'QUEUED'
   ORDER BY id
   FOR UPDATE SKIP LOCKED
   LIMIT 1;
   ```
   - `FOR UPDATE` locks the chosen row so other workers can't claim it.
   - `SKIP LOCKED` lets other workers **skip locked rows and grab the next available job** instead of waiting in a queue of locks — N workers process N different jobs concurrently without double-claiming.
   - Row status is updated to `RUNNING` and transaction committed immediately (lock held only for milliseconds, **not** during the whole sandbox run).
   - A partial index `ix_submissions_queued_poll` on `(status, id) WHERE status = 'QUEUED'` (created in Alembic migration `0001`) keeps queue polling fast even with millions of historical completed submissions, because the index only ever contains currently queued rows.
3. **Crash-safe recovery with stale-age guard:** on startup workers requeue only `RUNNING` jobs older than `stale_after_sec` (120s) — so a restarting worker never steals or double-runs a job currently executing on a healthy peer worker.

## API Endpoints

| Method | Path | Description | Status Codes |
|---|---|---|---|
| `GET` | `/api/v1/problems` | List problems (slug, title, difficulty, limits) | `200` |
| `GET` | `/api/v1/problems/{slug}` | Problem detail + sample cases (never hidden ones) | `200`, `404` |
| `POST` | `/api/v1/submissions` | Submit code: `{"problem_slug": "a-plus-b", "language": "python", "code": "..."}` | `202` (queued), `404`, `413`, `422` |
| `GET` | `/api/v1/submissions/{id}` | Poll submission status, verdict, per-test times, and details | `200`, `404` |
| `GET` | `/health` | Liveness check | `200` |

Swagger UI: `http://localhost:8002/docs`

## Quick Start (Docker Compose — full stack)

API runs on **port 8002**, Postgres on host port **5434** (no conflict with other projects on 5432/8000).

```bash
# Linux (Docker socket at /var/run/docker.sock):
docker compose up --build -d

# macOS with Docker Desktop (socket at ~/.docker/run/docker.sock):
DOCKER_SOCKET="$HOME/.docker/run/docker.sock" docker compose up --build -d
```

Scale workers horizontally by changing the pool size:
```bash
DOCKER_SOCKET="$HOME/.docker/run/docker.sock" WORKER_POOL_SIZE=8 docker compose up -d worker
```

Try a submission:
```bash
curl -X POST http://localhost:8002/api/v1/submissions \
  -H "Content-Type: application/json" \
  -d '{"problem_slug": "fibonacci", "code": "n = int(input())\na, b = 0, 1\nfor _ in range(n): a, b = b, a + b\nprint(a)\n"}'

# Returns 202 with {"id": 1, "status": "QUEUED", ...}; poll until COMPLETED:
curl http://localhost:8002/api/v1/submissions/1
```

## Local Development & Tests

Tests require Docker running and PostgreSQL reachable on `localhost:5434` (they create and drop an isolated `codeforge_test` database and run real sandbox containers):

```bash
docker compose up -d db
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -v

# Run API locally on :8002 (auto-detects Docker socket on macOS/Linux):
alembic upgrade head
uvicorn app.main:app --reload --port 8002

# Run worker locally (separate terminal):
python -m app.worker

# Run stress demo against live stack:
python scripts/judge_demo.py --base-url http://localhost:8002 --count 40
```

## Project Layout
```
app/
  main.py            FastAPI app + startup seeding
  config.py          Env settings + cross-platform Docker socket auto-detection
  models.py          Problem, TestCase, Submission (SQLAlchemy ORM)
  schemas.py         Pydantic request/response models
  queue.py           FOR UPDATE SKIP LOCKED claim + stale-job recovery
  worker.py          Thread-pool worker loop + verdict persistence
  runner.py          Isolated Docker container runner (cgroups, namespaces, timeouts)
  seed.py            4 seeded DSA problems with public + hidden test cases
  routers/           REST endpoints for problems and submissions
sandbox/
  harness.py         In-container test harness (stdin/stdout compare, timeouts, OOM detection)
alembic/             Schema migrations (indexes + partial queue-poll index)
scripts/             judge_demo.py stress & throughput script
tests/               Pytest suite (runner security + queue concurrency + API E2E)
```
