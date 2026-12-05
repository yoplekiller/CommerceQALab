"""결제 승인 · 취소 (PAY-02~04, docs/04_STATE_MACHINE.md §4)."""
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import AppError
from ..models import Order, Payment, PaymentCancel, User, utcnow
from ..payments.base import DECLINE_CODES, PaymentGateway, PgError
from . import orders as osvc

log = logging.getLogger("app.payments")
PAID_LIKE = {osvc.PAID, osvc.PARTIALLY_CANCELLED, osvc.PREPARING, osvc.SHIPPED, osvc.DELIVERED}


def confirm_payment(db: Session, pg: PaymentGateway, user: User, payment_key: str, order_no: str, amount: int) -> Payment:
    # 주문 행 잠금: 같은 주문에 대한 승인 요청(키가 달라도)을 직렬화 → 결제 1건 보장
    order = osvc.lock_order(db, order_no, user.id)
    if order.status in PAID_LIKE:
        raise AppError(409, "ALREADY_PAID", "이미 결제된 주문입니다")
    if order.status not in osvc.BEFORE_PAYMENT:
        raise AppError(409, "ORDER_NOT_PAYABLE", "결제할 수 없는 주문입니다", {"status": order.status})
    if order.expires_at <= utcnow():
        raise AppError(409, "ORDER_EXPIRED", "결제 기한이 지난 주문입니다")
    # PAY-02 / SEC-04: 클라이언트가 보낸 금액이 아니라 서버에 저장된 주문 금액이 기준. PG 호출 전에 막는다.
    if amount != order.total_amount:
        log.warning("amount mismatch order=%s expected=%s got=%s", order_no, order.total_amount, amount)
        raise AppError(400, "AMOUNT_MISMATCH", "결제 금액이 주문 금액과 다릅니다")
    if order.status == osvc.PAYMENT_FAILED:
        osvc.transition(db, order, osvc.PENDING_PAYMENT, "PAYMENT_RETRY")

    try:
        approval = pg.confirm(payment_key, order_no, amount)
    except PgError as e:
        if e.code not in DECLINE_CODES:  # 잘못된 키 등: 주문 상태는 그대로
            db.rollback()
            raise AppError(400, "PG_ERROR", e.message, {"pg_code": e.code})
        db.add(Payment(order_id=order.id, provider=pg.provider, payment_key=payment_key, status="ABORTED",
                       amount=amount, failure_code=e.code))
        osvc.transition(db, order, osvc.PAYMENT_FAILED, e.code)
        db.commit()
        raise AppError(400, "PAYMENT_DECLINED", e.message, {"pg_code": e.code})

    try:
        payment = Payment(order_id=order.id, provider=pg.provider, payment_key=approval.payment_key, status="DONE",
                          amount=approval.amount, method=approval.method, approved_at=utcnow())
        db.add(payment)
        osvc.transition(db, order, osvc.PAID, "PAYMENT_APPROVED")
        db.commit()
    except Exception:
        # PG는 승인했는데 우리 DB 반영이 실패한 경우: 돈만 빠져나가지 않게 PG에 즉시 취소(망취소)를 요청한다.
        db.rollback()
        log.exception("DB 반영 실패 → 망취소 시도 payment_key=%s", payment_key)
        try:
            pg.cancel(payment_key, amount, "주문 반영 실패 자동 취소")
        except PgError:
            log.exception("망취소 실패 — 수동 대사 필요 payment_key=%s", payment_key)
        raise AppError(500, "PAYMENT_ROLLED_BACK", "결제를 처리하지 못해 승인을 취소했습니다")
    db.refresh(payment)
    return payment


def cancel_payment(db: Session, pg: PaymentGateway, user: User, payment_key: str,
                   amount: int | None, reason: str) -> Payment:
    found = db.scalar(select(Payment).where(Payment.payment_key == payment_key))
    is_admin = user.role == "admin"
    order = db.get(Order, found.order_id) if found else None
    if found is None or (not is_admin and order.user_id != user.id):
        raise AppError(404, "NOT_FOUND", "결제를 찾을 수 없습니다")

    # 잠금 순서: 주문 → 결제 (승인·만료 배치와 같은 순서로 교착 방지)
    order = osvc.lock_order(db, order.order_no)
    payment = db.scalar(select(Payment).where(Payment.id == found.id)
                        .with_for_update().execution_options(populate_existing=True))
    if order.status not in (osvc.PAID, osvc.PARTIALLY_CANCELLED) or payment.status not in ("DONE", "PARTIAL_CANCELED"):
        raise AppError(409, "NOT_CANCELLABLE", "취소할 수 없는 상태입니다 (출고 준비 이후이거나 이미 취소됨)",
                       {"order_status": order.status, "payment_status": payment.status})
    cancel_amount = payment.balance if amount is None else amount
    if cancel_amount > payment.balance:
        raise AppError(400, "CANCEL_AMOUNT_EXCEEDS_BALANCE", "취소 금액이 남은 결제 금액보다 큽니다",
                       {"balance": payment.balance, "requested": cancel_amount})

    try:
        result = pg.cancel(payment_key, cancel_amount, reason)
    except PgError as e:
        db.rollback()
        raise AppError(400, "PG_ERROR", e.message, {"pg_code": e.code})

    payment.cancelled_amount = payment.cancelled_amount + cancel_amount
    fully = payment.cancelled_amount == payment.amount
    payment.status = "CANCELED" if fully else "PARTIAL_CANCELED"
    db.add(PaymentCancel(payment_id=payment.id, amount=cancel_amount, reason=reason,
                         pg_transaction_key=result.transaction_key))
    osvc.transition(db, order, osvc.CANCELLED if fully else osvc.PARTIALLY_CANCELLED,
                    f"{'REFUND' if fully else 'PARTIAL_REFUND'}:{cancel_amount}")
    db.commit()
    db.refresh(payment)
    return payment
