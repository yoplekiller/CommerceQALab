"""QA 전용 API. APP_ENV=production이면 라우터 자체를 등록하지 않는다(main.py) + 토큰 검사."""
import hmac
from datetime import timedelta

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..errors import AppError
from ..models import (CartItem, LoginAttempt, Coupon, MockPgTransaction, Order, OrderStatusHistory, Product, StockMovement, User,
                      WebhookEvent, utcnow)
from ..security_events import audit, detected_attack
from ..seed import reset_and_seed
from ..services import orders as svc
from .orders import order_out


def require_qa_token(x_qa_token: str | None = Header(None)) -> None:
    if not x_qa_token or not hmac.compare_digest(x_qa_token, settings.qa_token):
        if x_qa_token:
            detected_attack("authz.qa_token_denied", "authz.qa_token", blocked=True)
        else:
            audit("authz.qa_token_missing", block="blocked")
        raise AppError(403, "FORBIDDEN", "QA 토큰이 올바르지 않습니다")


router = APIRouter(prefix="/api/qa", tags=["qa"], dependencies=[Depends(require_qa_token)])
# 장애 관리·정합성·대사: 관리자 API와 같은 동작을 QA 토큰으로 (/api/qa/faults, /api/qa/integrity, /api/qa/jobs/reconcile)
from .faults_admin import build as _build_faults  # noqa: E402

faults_router = _build_faults("/api/qa", require_qa_token)


class StatusIn(BaseModel):
    status: str = Field(max_length=30)


@router.post("/reset")
def reset():
    return reset_and_seed()


@router.get("/status")
def status(db: Session = Depends(get_db)):
    count = lambda m: db.scalar(select(func.count()).select_from(m))  # noqa: E731
    return {
        "env": settings.app_env,
        "counts": {
            "users": count(User), "products": count(Product), "cart_items": count(CartItem),
            "coupons": count(Coupon), "orders": count(Order),
        },
    }


@router.post("/orders/{order_no}/transition")
def qa_transition(order_no: str, body: StatusIn, db: Session = Depends(get_db)):
    """상태 머신을 그대로 거치는 전이 (3단계 결제 연동 전까지 결제 결과를 대신한다)."""
    order = svc.lock_order(db, order_no)
    svc.transition(db, order, body.status, "QA_TRANSITION")
    db.commit()
    return order_out(order)


@router.post("/orders/{order_no}/force-status")
def qa_force_status(order_no: str, body: StatusIn, db: Session = Depends(get_db)):
    """테스트 준비용: 규칙·부수효과 없이 상태만 바꾼다. 이력에 FORCED로 남긴다."""
    if body.status not in svc.ALL_STATUSES:
        raise AppError(400, "UNKNOWN_STATUS", f"알 수 없는 상태: {body.status}")
    order = svc.lock_order(db, order_no)
    db.add(OrderStatusHistory(order_id=order.id, from_status=order.status, to_status=body.status, reason="QA_FORCED"))
    order.status = body.status
    db.commit()
    return order_out(order)


@router.post("/orders/{order_no}/expire-now")
def qa_expire_now(order_no: str, db: Session = Depends(get_db)):
    """결제 기한을 과거로 당긴다 (5분을 기다리지 않고 만료 시나리오 테스트)."""
    order = svc.lock_order(db, order_no)
    order.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    return order_out(order)


@router.post("/login-attempts/expire")
def qa_expire_login_lock(email: str, db: Session = Depends(get_db)):
    """로그인 잠금 시간을 과거로 당긴다 (5분을 기다리지 않고 잠금 해제 시나리오 테스트)."""
    row = db.get(LoginAttempt, email.lower())
    if row is None:
        raise AppError(404, "NOT_FOUND", "로그인 시도 기록 없음")
    row.locked_until = utcnow() - timedelta(seconds=1) if row.locked_until else None
    db.commit()
    return {"email": row.email, "failed_count": row.failed_count}


@router.post("/jobs/expire-orders")
def qa_run_expiry(db: Session = Depends(get_db)):
    """결제 만료 배치를 즉시 1회 실행한다 (원래는 주기적으로 자동 실행)."""
    return {"expired": svc.expire_overdue(db)}


@router.get("/stock-movements/{product_id}")
def qa_stock_movements(product_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(select(StockMovement).where(StockMovement.product_id == product_id).order_by(StockMovement.id))
    return [{"delta": m.delta, "reason": m.reason, "order_id": m.order_id, "memo": m.memo} for m in rows]


@router.get("/webhook-events")
def qa_webhook_events(payment_key: str | None = None, db: Session = Depends(get_db)):
    stmt = select(WebhookEvent).order_by(WebhookEvent.id)
    if payment_key:
        stmt = stmt.where(WebhookEvent.payment_key == payment_key)
    return [{"event_id": e.event_id, "payment_key": e.payment_key, "status": e.payload.get("data", {}).get("status"),
             "process_status": e.process_status, "note": e.note, "received_count": e.received_count}
            for e in db.scalars(stmt)]


@router.get("/mock-pg/{payment_key}")
def qa_mock_pg_tx(payment_key: str, db: Session = Depends(get_db)):
    """PG 쪽 기록 조회 (실제로는 PG 관리자 화면에서 보는 정보)."""
    tx = db.scalar(select(MockPgTransaction).where(MockPgTransaction.payment_key == payment_key))
    if tx is None:
        raise AppError(404, "NOT_FOUND", "PG 기록 없음")
    return {"payment_key": tx.payment_key, "order_no": tx.order_no, "status": tx.status,
            "amount": tx.amount, "cancelled_amount": tx.cancelled_amount}
