"""Sandboxed Docker execution engine.

Security & isolation layers (defense in depth):
  1. Network disabled (`network_mode="none"`) — no internet, no exfiltration, no package installs.
  2. Resource limits via Linux cgroups: memory + swap cap, CPU limit (nano_cpus), PID limit (anti fork-bomb).
  3. Read-only root filesystem + small bounded tmpfs `/tmp` (noexec, nosuid) — zero host directories mounted.
  4. Non-root execution inside container (`uid 65534`), `cap_drop=["ALL"]`, `no-new-privileges`.
  5. Code + test cases are passed as zlib-compressed, chunked base64 argv and written into `/tmp` by a
     tiny bootstrap INSIDE the container (works identically for local runs and containerized workers,
     avoiding Docker sibling-container bind-mount path issues).
  6. Per-test timeout inside harness (SIGKILL to process group) PLUS a host-side hard wall-clock kill
     (`container.kill()`) if the container itself hangs.
  7. Ephemeral container removed in `finally` after every submission.
"""

import base64
import json
import time
import zlib

import docker
from docker.errors import DockerException, ImageNotFound

from app.config import settings

MAX_ARG_CHUNK = 65_536  # safely below Linux MAX_ARG_STRLEN (128 KiB per single argv entry)
MAX_B64_BYTES = 1_500_000  # stay well below Linux ARG_MAX (~2 MiB) for total command line

BOOTSTRAP = (
    "import sys, json, zlib, base64, os\n"
    'raw = zlib.decompress(base64.b64decode("".join(sys.argv[1:])))\n'
    "spec = json.loads(raw)\n"
    'open("/tmp/solution.py", "w").write(spec["code"])\n'
    'open("/tmp/cases.json", "w").write(json.dumps(spec["cases"]))\n'
    'open("/tmp/harness.py", "w").write(spec["harness"])\n'
    'os.execv(sys.executable, [sys.executable, "-B", "/tmp/harness.py"])\n'
)


class DockerRunner:
    def __init__(self, docker_client: docker.DockerClient | None = None, image: str | None = None):
        if docker_client is not None:
            self.client = docker_client
        elif settings.docker_host:
            self.client = docker.DockerClient(base_url=settings.docker_host)
        else:
            self.client = docker.from_env()
        self.image = image or settings.docker_image
        self._image_ready = False
        self._harness_src: str | None = None

    def ensure_image(self) -> None:
        if not self._image_ready:
            try:
                self.client.images.get(self.image)
            except ImageNotFound:
                self.client.images.pull(self.image)
            self._image_ready = True

    def _harness_code(self) -> str:
        if self._harness_src is None:
            from app.runner import __file__ as runner_file
            from pathlib import Path
            self._harness_src = (
                Path(runner_file).resolve().parent.parent / "sandbox" / "harness.py"
            ).read_text(encoding="utf-8")
        return self._harness_src

    def execute(self, code: str, test_cases: list[dict], time_limit_ms: int, memory_limit_mb: int) -> dict:
        """Run user `code` against `test_cases` inside an isolated container. Returns verdict dict."""
        self.ensure_image()
        container = None
        try:
            cases_payload = [
                {**tc, "time_limit_ms": time_limit_ms} for tc in test_cases
            ]
            payload = json.dumps(
                {
                    "code": code,
                    "cases": cases_payload,
                    "harness": self._harness_code(),
                }
            ).encode("utf-8")
            b64 = base64.b64encode(zlib.compress(payload, level=6)).decode("ascii")
            if len(b64) > MAX_B64_BYTES:
                return self._fallback_result("RE", test_cases, "Test payload exceeds sandbox size limit")
            chunks = [b64[i : i + MAX_ARG_CHUNK] for i in range(0, len(b64), MAX_ARG_CHUNK)]

            container = self.client.containers.create(
                self.image,
                command=["python3", "-B", "-c", BOOTSTRAP, *chunks],
                detach=True,
                network_mode="none",
                read_only=True,
                user="65534:65534",
                mem_limit=f"{memory_limit_mb}m",
                memswap_limit=f"{memory_limit_mb}m",
                nano_cpus=500_000_000,  # 0.5 CPU core per submission
                pids_limit=64,  # fork-bomb protection
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
                tmpfs={"/tmp": "rw,noexec,nosuid,size=16m,mode=1777"},
                environment={
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONIOENCODING": "utf-8",
                    "HOME": "/tmp",
                },
            )
            container.start()

            # Host-side hard wall-clock deadline (backstop above in-container per-test timeouts)
            num_cases = max(1, len(test_cases))
            hard_deadline = min(
                settings.max_container_wall_sec,
                (time_limit_ms * num_cases) / 1000.0 + 8.0,
            )
            start = time.monotonic()
            oom_killed = False
            status = "running"
            while time.monotonic() - start < hard_deadline:
                container.reload()
                status = container.status
                if status == "exited":
                    oom_killed = bool(container.attrs.get("State", {}).get("OOMKilled"))
                    break
                time.sleep(0.03)
            else:
                container.kill()
                container.reload()

            if oom_killed:
                return self._fallback_result("MLE", test_cases, "Container exceeded memory limit (OOM killed)")

            exit_code = container.attrs.get("State", {}).get("ExitCode")
            if status != "exited":
                return self._fallback_result("TLE", test_cases, f"Hard wall limit ({hard_deadline:.1f}s) exceeded")

            raw_stdout = container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace").strip()
            try:
                return json.loads(raw_stdout.splitlines()[-1])
            except (ValueError, IndexError):
                logs = container.logs(stdout=True, stderr=True).decode("utf-8", errors="replace")[-800:]
                verdict = "MLE" if exit_code == 137 else "RE"
                return self._fallback_result(
                    verdict, test_cases, f"Sandbox exited with code {exit_code}. Logs: {logs}"
                )
        except DockerException as exc:
            return self._fallback_result("RE", test_cases, f"Sandbox infrastructure error: {exc}")
        finally:
            if container is not None:
                try:
                    container.remove(force=True)
                except DockerException:
                    pass

    @staticmethod
    def _fallback_result(verdict: str, test_cases: list[dict], detail: str) -> dict:
        return {
            "verdict": verdict,
            "passed_count": 0,
            "total_count": len(test_cases),
            "runtime_ms": None,
            "results": [{"index": 0, "verdict": verdict, "time_ms": 0.0, "detail": detail[:400]}],
        }
