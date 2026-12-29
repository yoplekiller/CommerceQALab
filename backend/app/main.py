import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from sqlalchemy import text

from .config import settings
from .db import SessionLocal, engine
from .errors import register_error_handlers
from .logging_setup import setup_logging
from .request_context import RequestContextMiddleware, route_templates
from . import faults
from .routers import admin, auth, cart, faults_admin, orders, payments, products, qa, qa_setup, webhooks
from .services.orders import expire_overdue
from .seed import seed_if_empty

setup_logging()  # 8단계: 한 줄 JSON 로그 (민감정보 제거)
log = logging.getLogger("app")


def _expire_once() -> None:
    with SessionLocal() as db:
        expired = expire_overdue(db)
    if expired:
        log.info("결제 만료로 취소된 주문: %s", expired)


async def _expiry_loop() -> None:
    """ORD-03: 결제 기한이 지난 주문을 주기적으로 취소한다."""
    while True:
        await asyncio.sleep(settings.expiry_sweep_interval_seconds)
        try:
            await asyncio.to_thread(_expire_once)
        except Exception:  # 한 번 실패해도 루프는 계속
            log.exception("expiry job failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_if_empty()
    faults.load(reason="startup")
    route_templates(app)
    task = asyncio.create_task(_expiry_loop())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(
    title="Commerce QA Lab API",
    version="0.5.0",
    description="결제·주문·재고·장애·보안 테스트용 커머스 QA 플랫폼 (5단계: 장애 주입)",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
register_error_handlers(app)
app.middleware("http")(faults.http_fault_middleware)  # QA-03: HTTP 오류·지연·타임아웃 주입


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


# 마지막에 추가한 미들웨어가 가장 바깥 → 장애 주입 응답에도 요청 ID와 접근 로그가 남는다
app.add_middleware(RequestContextMiddleware)

for r in (auth.router, products.router, cart.router, orders.router, payments.router, webhooks.router,
          admin.router, faults_admin.admin_router):
    app.include_router(r)
if settings.pg_provider == "mock":
    app.include_router(payments.mock_router)
if not settings.is_production:  # QA-02
    app.include_router(qa.router)
    app.include_router(qa.faults_router)
    if settings.pg_provider == "mock":  # 주문 셋업은 Mock PG 결제를 거친다 (7단계, QA-08)
        app.include_router(qa_setup.router)


@app.get("/api/health", tags=["health"])
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok", "env": settings.app_env}
