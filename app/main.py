from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.routers import problems, submissions
from app.seed import seed_problems


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_problems()
    yield


app = FastAPI(
    title="CodeForge — Sandboxed Code Execution Engine",
    description="Online judge that runs untrusted code in isolated Docker containers with CPU, memory, PID, and network limits.",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(problems.router)
app.include_router(submissions.router)


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    return {"status": "ok"}
