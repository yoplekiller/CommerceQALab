import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from sqlalchemy import text

from .config import settings
from .db import engine
from .errors import register_error_handlers
from .routers import admin, auth, cart, products, qa
from .seed import seed_if_empty

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed_if_empty()
    yield


app = FastAPI(
    title="Commerce QA Lab API",
    version="0.1.0",
    description="결제·주문·재고·장애·보안 테스트용 커머스 QA 플랫폼 (1단계 MVP)",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
register_error_handlers(app)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


for r in (auth.router, products.router, cart.router, admin.router):
    app.include_router(r)
if not settings.is_production:  # QA-02
    app.include_router(qa.router)


@app.get("/api/health", tags=["health"])
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok", "env": settings.app_env}
