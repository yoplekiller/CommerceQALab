from fastapi import APIRouter, Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..errors import AppError
from ..models import Order, Payment, User
from ..payments import mock_pg
from ..payments.gateway import gateway_for_key, gateway_for_provider, toss_enabled
from ..schemas import MockCheckoutIn, PaymentCancelIn, PaymentConfirmIn, PaymentOut
from ..security import get_current_user
from ..services.idempotency import run_idempotent
from ..services.payments import cancel_payment, confirm_payment

router = APIRouter(tags=["payments"])
mock_router = APIRouter(prefix="/api/mock-pg", tags=["mock-pg"])


@mock_router.post("/checkout")
def mock_checkout(body: MockCheckoutIn, db: Session = Depends(get_db)):
    """[Mock PG] 결제창 인증 흉내. 실제로는 브라우저가 PG 결제창에서 카드 인증을 마치고 받는 값이다.
    amount는 클라이언트가 정한 값 그대로 인증된다 → 변조 시나리오를 재현할 수 있다."""
    if db.scalar(select(Order.id).where(Order.order_no == body.order_no)) is None:
        raise AppError(404, "NOT_FOUND", "주문을 찾을 수 없습니다")
    return mock_pg.checkout(body.order_no, body.amount, body.scenario)


@router.post("/api/payments/confirm", response_model=PaymentOut)
def confirm(
    body: PaymentConfirmIn,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    def handler():
        p = confirm_payment(db, gateway_for_key(body.payment_key), user, body.payment_key, body.order_no, body.amount)
        return 200, PaymentOut.model_validate(p).model_dump()

    return run_idempotent(user.id, idempotency_key, "payments.confirm", body.model_dump(), handler)


@router.post("/api/payments/{payment_key}/cancel", response_model=PaymentOut)
def cancel(payment_key: str, body: PaymentCancelIn,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """전체 취소(cancel_amount 생략) 또는 부분 취소. 주문 주인 또는 관리자."""
    provider = db.scalar(select(Payment.provider).where(Payment.payment_key == payment_key))
    # 없는 결제·남의 결제는 cancel_payment가 404로 처리한다(PG를 부르기 전). 결제를 만든 PG로 취소한다.
    # PG 객체는 만들기만 하고 호출은 검사 뒤에 한다(토스 미설정이어도 여기서 실패하지 않음).
    pg = gateway_for_provider(provider) if provider else gateway_for_key(payment_key)
    return cancel_payment(db, pg, user, payment_key, body.cancel_amount, body.reason)


@router.get("/api/payments/config")
def payment_config(user: User = Depends(get_current_user)):
    """화면이 고를 결제 방식. 토스 클라이언트 키는 브라우저 결제창용 공개 키라 내려줘도 된다(시크릿 키는 절대 안 내려줌)."""
    return {
        "default_provider": settings.pg_provider if toss_enabled() else "mock",
        "toss": {"enabled": toss_enabled(), "client_key": settings.toss_client_key if toss_enabled() else None},
    }
