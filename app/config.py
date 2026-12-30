import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def detect_docker_host() -> str | None:
    """Locate the Docker daemon socket across Linux, macOS (Docker Desktop), and CI.

    Priority: explicit DOCKER_HOST -> /var/run/docker.sock -> ~/.docker/run/docker.sock.
    Returns None to let the Docker SDK use its default context if none match.
    """
    env_host = os.environ.get("DOCKER_HOST")
    if env_host:
        return env_host
    candidates = [
        Path("/var/run/docker.sock"),
        Path.home() / ".docker" / "run" / "docker.sock",
    ]
    for sock in candidates:
        if sock.exists():
            return f"unix://{sock}"
    return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "CodeForge"
    database_url: str = "postgresql+psycopg://codeforge:codeforge@localhost:5434/codeforge"

    docker_host: str | None = detect_docker_host()
    docker_image: str = "python:3.12-slim"

    worker_pool_size: int = 4
    worker_poll_interval_sec: float = 0.2
    max_code_bytes: int = 65_536

    # Hard wall-clock cap per submission container (backstop even if harness hangs)
    max_container_wall_sec: float = 30.0


settings = Settings()
