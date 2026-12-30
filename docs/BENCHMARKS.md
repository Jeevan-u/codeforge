# CodeForge Benchmarks & Safety Validation

All numbers are **measured on a real running system** (`scripts/judge_demo.py` against the full Docker Compose stack: FastAPI container + worker container + PostgreSQL 16 container, spawning sibling `python:3.12-slim` sandbox containers).

## Test Environment
- **Hardware:** MacBook Pro (Apple Silicon, 8 CPU cores), macOS, Docker Desktop 29.8
- **Sandbox image:** `python:3.12-slim` (pre-pulled so cold image pulls don't skew timings)
- **Workload mix (5 problems/cases):** each submission runs up to 5 test cases inside its container. The mix intentionally includes:
  - 40% `AC` (correct A+B and Fibonacci solutions)
  - 20% `WA` (wrong answer)
  - 20% `RE` (runtime exception)
  - 20% `TLE` (infinite loop, killed by 2s per-test timeout; 20% of the workload spends full 2-second timeouts!)
- **Measurement protocol:** truncate `submissions`, submit 40 jobs as fast as HTTP accepts them, poll until all 40 reach `status=COMPLETED`, measure wall time and verdict correctness.

## 1. Worker Pool Scaling (Mixed AC / WA / RE / TLE Workload, 40 Submissions)

| Worker pool size | Wall time | Judged throughput | Turnaround p50 | Turnaround p95 | Verdict accuracy | Max `execution_count` |
|---:|---:|---:|---:|---:|---:|---:|
| 4 workers | 10.46 s | **3.82 sub/s** | 4.72 s | 9.24 s | **40 / 40 (100%)** | 1 |
| 8 workers | 7.37 s | **5.43 sub/s** | 3.91 s | 6.76 s | **40 / 40 (100%)** | 1 |

- Doubling worker pool from 4 → 8 raised mixed-workload throughput by **42%** (3.82 → 5.43 sub/s) and cut p95 turnaround latency by **27%** (9.24 s → 6.76 s), **despite 20% of jobs being 2-second TLE infinite loops**.
- Every one of the 40 submissions was claimed and executed **exactly once** (`execution_count = 1` verified via SQL across all rows).

## 2. Fast-Path Throughput (All Accepted Submissions)

- **8.56 submissions/s** (60 `fibonacci` AC submissions across all 5 sample + hidden test cases = **300 test-case executions inside 60 isolated containers**) completed in **7.01 s** with pool size = 8 and **0 unfinished jobs**.

## 3. Sandbox Safety Tests (Automated in `pytest`)

| Attack / stress scenario | Mechanism tested | Measured outcome |
|---|---|---|
| Infinite loop (`while True: pass`) | Per-test `communicate(timeout=...)` + process-group `SIGKILL` + host wall deadline | `TLE` in **< 6 s** (test uses 600 ms limit) |
| Memory bomb (allocating 1 MB buffers in a loop, 96 MB limit) | cgroup `memory.limit_in_bytes` / `memory.max` + `/sys/fs/cgroup/memory.events` `oom_kill` delta | `MLE` verdict |
| Fork bomb (`while True: os.fork()`) | cgroup `pids_limit=64` | Contained to `RE`/`TLE` in **< 8 s**; host unaffected; subsequent normal submission still `AC` |
| Network exfiltration (`urllib.request.urlopen("https://example.com")`) | `network_mode="none"` | Connection fails immediately (`RE`); code cannot reach network |
| Write to system dir (`open('/usr/evil.txt', 'w')`) | `read_only=True` rootfs + non-root `uid 65534` | Blocked (`Read-only file system` -> `RE`) |
| Concurrent queue race (8 threads × 40 queued jobs) | `SELECT ... FOR UPDATE SKIP LOCKED` | **40 unique IDs claimed, 0 duplicates, `execution_count = 1` for all** |
| Container cleanup after burst | `container.remove(force=True)` in `finally` | `docker ps --filter ancestor=python:3.12-slim` = **0 containers remaining** |

## Reproducing

```bash
# macOS (Docker Desktop):
export DOCKER_SOCKET="$HOME/.docker/run/docker.sock"
# Linux:
# export DOCKER_SOCKET=/var/run/docker.sock

docker compose up --build -d
docker compose exec db psql -U codeforge -d codeforge -c "TRUNCATE submissions RESTART IDENTITY CASCADE;"
python scripts/judge_demo.py --base-url http://localhost:8002 --count 40

WORKER_POOL_SIZE=8 docker compose up -d --force-recreate worker
docker compose exec db psql -U codeforge -d codeforge -c "TRUNCATE submissions RESTART IDENTITY CASCADE;"
python scripts/judge_demo.py --base-url http://localhost:8002 --count 40
```
