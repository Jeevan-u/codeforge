import time

import pytest

from app.runner import DockerRunner

ADD_CASES = [
    {"input": "2 3\n", "expected_output": "5"},
    {"input": "-10 25\n", "expected_output": "15"},
]


def test_verdict_ac(docker_runner: DockerRunner):
    res = docker_runner.execute(
        "a, b = map(int, input().split())\nprint(a + b)\n", ADD_CASES, time_limit_ms=2000, memory_limit_mb=128
    )
    assert res["verdict"] == "AC"
    assert res["passed_count"] == 2
    assert res["runtime_ms"] > 0


def test_verdict_wa(docker_runner: DockerRunner):
    res = docker_runner.execute(
        "a, b = map(int, input().split())\nprint(a - b)\n", ADD_CASES, time_limit_ms=2000, memory_limit_mb=128
    )
    assert res["verdict"] == "WA"
    assert res["passed_count"] == 0
    assert res["total_count"] == 2


def test_verdict_re_runtime_exception(docker_runner: DockerRunner):
    res = docker_runner.execute(
        "raise RuntimeError('intentional-crash')\n", ADD_CASES, time_limit_ms=2000, memory_limit_mb=128
    )
    assert res["verdict"] == "RE"
    assert "intentional-crash" in res["results"][0]["detail"]


def test_verdict_tle_infinite_loop_killed_fast(docker_runner: DockerRunner):
    t0 = time.monotonic()
    res = docker_runner.execute("while True:\n    pass\n", ADD_CASES, time_limit_ms=600, memory_limit_mb=128)
    elapsed = time.monotonic() - t0
    assert res["verdict"] == "TLE"
    assert elapsed < 6.0  # killed promptly, not hung forever


def test_verdict_mle_memory_limit(docker_runner: DockerRunner):
    code = "x = []\nwhile True:\n    x.append(b'a' * (1024 * 1024))\n"
    res = docker_runner.execute(code, ADD_CASES, time_limit_ms=5000, memory_limit_mb=96)
    assert res["verdict"] == "MLE"


def test_sandbox_blocks_network_access(docker_runner: DockerRunner):
    code = (
        "import urllib.request\n"
        "urllib.request.urlopen('https://example.com', timeout=3).read()\n"
        "print('5')\n"
    )
    res = docker_runner.execute(code, [{"input": "", "expected_output": "5"}], 3000, 128)
    assert res["verdict"] == "RE"
    assert "example.com" in res["results"][0]["detail"] or "Errno" in res["results"][0]["detail"]


def test_sandbox_cannot_write_to_root_filesystem(docker_runner: DockerRunner):
    code = (
        "with open('/usr/evil.txt', 'w') as f:\n"
        "    f.write('pwned')\n"
        "print('5')\n"
    )
    res = docker_runner.execute(code, [{"input": "", "expected_output": "5"}], 2000, 128)
    assert res["verdict"] == "RE"  # PermissionError / Read-only file system


def test_fork_bomb_is_contained_by_pid_limit(docker_runner: DockerRunner):
    bomb = "import os\nwhile True:\n    os.fork()\n"
    t0 = time.monotonic()
    res = docker_runner.execute(bomb, ADD_CASES, time_limit_ms=1500, memory_limit_mb=128)
    elapsed = time.monotonic() - t0
    assert res["verdict"] in {"RE", "TLE"}
    assert elapsed < 8.0

    # Host and Docker daemon are unaffected — next submission runs normally
    ok = docker_runner.execute("a, b = map(int, input().split())\nprint(a+b)\n", ADD_CASES, 2000, 128)
    assert ok["verdict"] == "AC"
