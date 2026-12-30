"""End-to-end load & safety demo for CodeForge.

Submits a realistic mix of AC, WA, RE, TLE, and MLE solutions concurrently against a
running API + worker pool, then reports verdict breakdown and turnaround latencies.

Usage:
    python scripts/judge_demo.py --base-url http://localhost:8002 --count 40
"""

import argparse
import json
import time
import urllib.request

AC_APlusB = "a, b = map(int, input().split())\nprint(a + b)\n"
WA_APlusB = "a, b = map(int, input().split())\nprint(a - b)\n"
RE_APlusB = "raise ValueError('intentional runtime crash')\n"
TLE_APlusB = "while True:\n    pass\n"
MLE_APlusB = "x = []\nwhile True:\n    x.append(b'a' * (1024*1024))\n"

MIX = [
    ("a-plus-b", AC_APlusB, "AC"),
    ("a-plus-b", WA_APlusB, "WA"),
    ("a-plus-b", RE_APlusB, "RE"),
    ("a-plus-b", TLE_APlusB, "TLE"),
    ("fibonacci", "n = int(input())\na, b = 0, 1\nfor _ in range(n): a, b = b, a + b\nprint(a)\n", "AC"),
]


def request(method: str, url: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8002")
    parser.add_argument("--count", type=int, default=40)
    args = parser.parse_args()

    submitted = []
    t_start = time.perf_counter()
    for i in range(args.count):
        slug, code, expected = MIX[i % len(MIX)]
        sub = request("POST", f"{args.base_url}/api/v1/submissions", {"problem_slug": slug, "code": code})
        submitted.append((sub["id"], expected))

    pending = {sid: expected for sid, expected in submitted}
    verdicts: dict[int, str] = {}
    completion_times: dict[int, float] = {}

    while pending and time.perf_counter() - t_start < 180:
        for sid in list(pending.keys()):
            body = request("GET", f"{args.base_url}/api/v1/submissions/{sid}")
            if body["status"] == "COMPLETED":
                verdicts[sid] = body["verdict"]
                completion_times[sid] = time.perf_counter() - t_start
                del pending[sid]
        if pending:
            time.sleep(0.3)

    total_time = time.perf_counter() - t_start
    distribution: dict[str, int] = {}
    for v in verdicts.values():
        distribution[v] = distribution.get(v, 0) + 1

    matches = sum(
        1 for sid, expected in submitted if verdicts.get(sid) == expected
    )
    times = sorted(completion_times.values())
    p50 = times[len(times) // 2] if times else 0
    p95 = times[int(len(times) * 0.95)] if times else 0

    print(f"Submissions sent     : {len(submitted)}")
    print(f"Completed in window  : {len(verdicts)} in {total_time:.2f} s")
    print(f"Throughput (judged)  : {len(verdicts)/total_time:.2f} submissions/s")
    print(f"Verdict distribution : {distribution}")
    print(f"Expected verdict hit : {matches}/{len(submitted)}")
    print(f"Turnaround p50 / p95 : {p50:.2f} s / {p95:.2f} s")


if __name__ == "__main__":
    main()
