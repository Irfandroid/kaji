import hashlib
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import guardrails, rag
from .cache import TTLCache
from .config import ROOT, Settings
from .gateway import GatewayMiddleware, RateLimiter
from .graph import build_graph
from .models import ModelGateway, ModelUnavailable
from .observability import log_event, request_id_var, setup_logging
from .security import User, ensure_secret, issue_token, require_role, seed_users, verify_login

STATIC_INDEX = ROOT / "static" / "index.html"


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=72)


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=8)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    setup_logging()
    if ensure_secret(settings):
        log_event("auth.ephemeral_secret", note="set KAJI_JWT_SECRET to keep tokens valid across restarts and workers")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.users = seed_users(settings)
        rag.init_db(settings.db_path)
        if rag.doc_count(settings.db_path) == 0 and Path(settings.dataset_path).exists():
            count = rag.ingest_jsonl(settings.db_path, settings.dataset_path)
            log_event("corpus.ingested", docs=count, source=settings.dataset_path)
        app.state.gateway = ModelGateway(settings)
        app.state.cache = TTLCache()
        app.state.graph = build_graph(app.state.gateway, settings.db_path)
        log_event("app.started", docs=rag.doc_count(settings.db_path), model_route=app.state.gateway.mode)
        yield

    app = FastAPI(title="Kaji", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.limiter = limiter
    app.add_middleware(GatewayMiddleware, settings=settings, limiter=limiter)

    @app.get("/", include_in_schema=False)
    async def index():
        if not STATIC_INDEX.exists():
            raise HTTPException(503, "Frontend not built")
        return FileResponse(STATIC_INDEX, media_type="text/html")

    @app.get("/api/health")
    async def health(request: Request):
        return {
            "status": "ok",
            "docs": rag.doc_count(settings.db_path),
            "model_route": request.app.state.gateway.mode,
        }

    @app.post("/api/auth/token")
    async def login(body: LoginRequest, request: Request):
        role = await run_in_threadpool(verify_login, request.app.state.users, body.username, body.password)
        if not role:
            raise HTTPException(401, "Invalid credentials")
        token = issue_token(settings, body.username, role)
        log_event("auth.login", username=body.username, role=role)
        return {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": settings.jwt_ttl_seconds,
            "role": role,
        }

    @app.get("/api/me")
    async def me(user: User = Depends(require_role("viewer"))):
        return {"username": user.username, "role": user.role}

    @app.post("/api/query")
    async def query(body: QueryRequest, request: Request, user: User = Depends(require_role("viewer"))):
        started = time.perf_counter()
        check = guardrails.check_input(body.question)
        log_event(
            "guardrails.input",
            blocked=check.blocked,
            injection_score=check.injection_score,
            pii_redacted=check.pii_redacted,
            flags=check.flags,
        )
        if check.blocked:
            raise HTTPException(400, "Query blocked by input guardrail: prompt injection pattern detected")

        cache_key = hashlib.sha256(f"{user.role}|{check.text}|{body.top_k}".encode()).hexdigest()
        result = request.app.state.cache.get(cache_key)
        cache_hit = result is not None
        if not cache_hit:
            try:
                result = await run_in_threadpool(
                    request.app.state.graph.invoke,
                    {"question": check.text, "top_k": body.top_k, "steps": []},
                )
            except ModelUnavailable as exc:
                log_event("model.unavailable", error=str(exc))
                raise HTTPException(503, "Model provider unavailable. Retry or unset KAJI_LLM_BASE_URL to use the local model.")
            request.app.state.cache.set(cache_key, result)

        output = result.get("grounding", {})
        response = {
            "answer": result.get("answer", ""),
            "citations": result.get("citations", []),
            "trace": {
                "plan": result.get("plan", []),
                "route": result.get("route", "local"),
                "steps": result.get("steps", []),
            },
            "guardrails": {
                "input": {
                    "pii_redacted": check.pii_redacted,
                    "injection_score": check.injection_score,
                    "blocked": False,
                    "flags": check.flags,
                },
                "output": output,
            },
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "request_id": request_id_var.get(),
        }
        log_event(
            "query.done",
            route=response["trace"]["route"],
            citations=len(response["citations"]),
            grounded=output.get("grounded"),
            latency_ms=response["latency_ms"],
            cache_hit=cache_hit,
        )
        return response

    @app.post("/api/ingest")
    async def ingest(request: Request, user: User = Depends(require_role("admin"))):
        if not Path(settings.dataset_path).exists():
            raise HTTPException(404, "Dataset file not found")
        count = await run_in_threadpool(rag.ingest_jsonl, settings.db_path, settings.dataset_path)
        request.app.state.cache.clear()
        log_event("corpus.ingested", docs=count, by=user.username)
        return {"docs": count}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
