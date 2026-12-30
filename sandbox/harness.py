"""In-container test harness. Runs INSIDE the isolated sandbox container as non-root.

Reads /tmp/cases.json (written into container tmpfs at startup), executes
/tmp/solution.py once per test case in a fresh subprocess with a hard per-test
wall timeout and process-group kill on timeout, and prints verdict JSON to stdout.
"""

import json
import os
import signal
import subprocess
import sys
import time


def normalize(text: str) -> str:
    """Judge-style whitespace normalization: trim trailing spaces per line and trailing blank lines."""
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def oom_kill_count() -> int:
    """Read cgroup v2 memory.events oom_kill counter to distinguish OOM kills from other SIGKILLs."""
    try:
        with open("/sys/fs/cgroup/memory.events", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("oom_kill "):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def main() -> None:
    with open("/tmp/cases.json", "r", encoding="utf-8") as f:
        cases = json.load(f)
    # Remove cases (including expected_output for hidden tests) from tmpfs BEFORE running
    # user code. `cases` stays only in this parent process's memory; each user submission
    # runs in a fresh `execve` subprocess and receives only `case["input"]` via stdin.
    os.unlink("/tmp/cases.json")

    default_tl_ms = 2000
    results = []
    max_runtime = 0.0
    passed = 0
    verdict_priority = {"AC": 0, "WA": 1, "RE": 2, "MLE": 3, "TLE": 4}
    worst = "AC"

    for idx, case in enumerate(cases):
        tl_ms = case.get("time_limit_ms", default_tl_ms)
        t0 = time.perf_counter()
        oom_before = oom_kill_count()
        proc = subprocess.Popen(
            [sys.executable, "-B", "/tmp/solution.py"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd="/tmp",
            start_new_session=True,  # own process group so we can kill children on timeout
        )
        verdict = "AC"
        detail = ""
        try:
            out, err = proc.communicate(input=case["input"], timeout=tl_ms / 1000.0)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            if proc.returncode != 0:
                # True cgroup OOM kill (oom_kill counter rose or Python MemoryError) vs ordinary RE
                if oom_kill_count() > oom_before or "MemoryError" in (err or ""):
                    verdict = "MLE"
                else:
                    verdict = "RE"
                detail = (err or f"exit code {proc.returncode}").strip()[-400:]
            elif normalize(out) == normalize(case["expected_output"]):
                verdict = "AC"
                passed += 1
            else:
                verdict = "WA"
                detail = (
                    f"expected={case['expected_output'].strip()[:120]!r}, "
                    f"got={out.strip()[:120]!r}"
                )
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            elapsed_ms = (time.perf_counter() - t0) * 1000
            verdict = "TLE"
            detail = f"exceeded {tl_ms} ms time limit"

        max_runtime = max(max_runtime, elapsed_ms)
        if verdict_priority[verdict] > verdict_priority[worst]:
            worst = verdict
        results.append({"index": idx, "verdict": verdict, "time_ms": round(elapsed_ms, 2), "detail": detail})

        # Fail fast on first non-AC for standard competitive programming behavior
        if verdict != "AC":
            break

    # Emit the final verdict as a single JSON line on stdout. User code stdout is captured
    # via PIPE above, so the container's own stdout belongs exclusively to this harness.
    # Docker's logging driver preserves stdout after the container exits (unlike tmpfs).
    sys.stdout.write(json.dumps({
        "verdict": worst,
        "passed_count": passed,
        "total_count": len(cases),
        "runtime_ms": round(max_runtime, 2),
        "results": results,
    }) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
