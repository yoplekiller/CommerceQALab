"""결제 승인 · 취소 (PAY-02~04, docs/04_STATE_MACHINE.md §4)."""
import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import faults
from ..errors import AppError
from ..log_safety import payment_ref
from ..models import Order, Payment, PaymentCancel, User, utcnow
from ..security_events import audit, detected_attack
from ..payments.base import DECLINE_CODES, PaymentGateway, PgError
from . import orders as osvc

log = logging.getLogger("app.payments")
PAID_LIKE = {osvc.PAID, osvc.PARTIALLY_CANCELLED, osvc.PREPARING, osvc.SHIPPED, osvc.DELIVERED}


def confirm_payment(db: Session, pg: PaymentGateway, user: User, payment_key: str, order_no: str, amount: int) -> Payment:
    # 주문 행 잠금: 같은 주문에 대한 승인 요청(키가 달라도)을 직렬화 → 결제 1건 보장
    order = osvc.lock_order(db, order_no, user.id)
    guard_off = faults.enabled("payment.duplicate_guard_off")  # [취약 모드] 기본 꺼짐
    if order.status in PAID_LIKE:  # 두 번 누르기도 같은 모양이라 공격으로 세지 않는다
        audit("payment.duplicate_confirm", rule_id="payment.already_paid", detection="detected", severity="low",
              block="not_blocked" if guard_off else "blocked", user_id=user.id, target_type="order", target_id=order.id,
              payment_ref=payment_ref(payment_key))
    if order.status in PAID_LIKE and not guard_off:
        raise AppError(409, "ALREADY_PAID", "이미 결제된 주문입니다")
    if order.status not in osvc.BEFORE_PAYMENT and not (guard_off and order.status in PAID_LIKE):
        raise AppError(409, "ORDER_NOT_PAYABLE", "결제할 수 없는 주문입니다", {"status": order.status})
    if order.status in osvc.BEFORE_PAYMENT and order.expires_at <= utcnow():
        raise AppError(409, "ORDER_EXPIRED", "결제 기한이 지난 주문입니다")
    # PAY-02 / SEC-04: 클라이언트가 보낸 금액이 아니라 서버에 저장된 주문 금액이 기준. PG 호출 전에 막는다.
    if amount != order.total_amount:
        log.warning("amount mismatch order=%s expected=%s got=%s", order_no, order.total_amount, amount)
        detected_attack("payment.amount_tampered", "payment.amount_mismatch", blocked=True, severity="high", user_id=user.id,
                        target_type="order", target_id=order.id, payment_ref=payment_ref(payment_key))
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

    fail_fault = faults.active("payment.fail_after_approval")
    try:
        if fail_fault:
            raise RuntimeError("[장애 주입] PG 승인 후 주문 반영 실패")
        payment = Payment(order_id=order.id, provider=pg.provider, payment_key=approval.payment_key, status="DONE",
                          amount=approval.amount, method=approval.method, approved_at=utcnow())
        db.add(payment)
        if order.status in osvc.BEFORE_PAYMENT and not faults.enabled("payment.skip_order_update"):
            osvc.transition(db, order, osvc.PAID, "PAYMENT_APPROVED")
        db.commit()
    except Exception:
        # PG는 승인했는데 우리 DB 반영이 실패한 경우: 돈만 빠져나가지 않게 PG에 즉시 취소(망취소)를 요청한다.
        db.rollback()
        if fail_fault and not fail_fault["compensate"]:
            # 망취소도 못 한 상황 재현 → 웹훅 또는 대사(reconcile)가 복구해야 한다
            log.error("DB 반영 실패, 망취소 생략(장애 주입) payment=%s", payment_ref(payment_key))
            raise AppError(500, "PAYMENT_PROCESSING_ERROR", "결제 반영 중 오류가 발생했습니다. 잠시 후 주문 상태를 확인해 주세요")
        log.exception("DB 반영 실패 → 망취소 시도 payment=%s", payment_ref(payment_key))
        try:
            pg.cancel(payment_key, amount, "주문 반영 실패 자동 취소")
        except PgError:
            log.exception("망취소 실패 — 수동 대사 필요 payment=%s", payment_ref(payment_key))
        raise AppError(500, "PAYMENT_ROLLED_BACK", "결제를 처리하지 못해 승인을 취소했습니다")
    db.refresh(payment)
    return payment


def cancel_payment(db: Session, pg: PaymentGateway, user: User, payment_key: str,
                   amount: int | None, reason: str) -> Payment:
    found = db.scalar(select(Payment).where(Payment.payment_key == payment_key))
    is_admin = user.role == "admin"
    order = db.get(Order, found.order_id) if found else None
    if found is None or (not is_admin and order.user_id != user.id):
        if found is not None:
            detected_attack("authz.foreign_resource", "authz.payment_owner", blocked=True, user_id=user.id,
                            target_type="payment", target_id=found.id)
        raise AppError(404, "NOT_FOUND", "결제를 찾을 수 없습니다")

    # 잠금 순서: 주문 → 결제 (승인·만료 배치와 같은 순서로 교착 방지)
    order = osvc.lock_order(db, order.order_no)
    payment = db.scalar(select(Payment).where(Payment.id == found.id)
                        .with_for_update().execution_options(populate_existing=True))
    if order.status not in (osvc.PAID, osvc.PARTIALLY_CANCELLED) or payment.status not in ("DONE", "PARTIAL_CANCELED"):
        raise AppError(409, "NOT_CANCELLABLE", "취소할 수 없는 상태입니다 (출고 준비 이후이거나 이미 취소됨)",
                       {"order_status": order.status, "payment_status": payment.status})
    cancel_amount = payment.balance if amount is None else amount
    if cancel_amount > payment.balance:  # 입력 실수도 흔하다 → 감사 기록
        audit("payment.cancel_exceeds_balance", rule_id="payment.cancel_balance", detection="detected", severity="low",
              block="blocked", user_id=user.id, target_type="payment", target_id=payment.id)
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


def sync_from_pg(db: Session, pg: PaymentGateway, payment_key: str, source: str) -> tuple[str, str]:
    """PG의 현재 상태를 진실로 보고 우리 DB를 맞춘다 (웹훅·대사 공통). 웹훅 본문은 신뢰하지 않고 PG에 다시 조회한다.
    반환: (APPLIED | IGNORED | FAILED, 설명)"""
    state = pg.get(payment_key)
    if state is None:
        return "IGNORED", "PG에 없는 결제"
    if db.scalar(select(Order.id).where(Order.order_no == state.order_no)) is None:
        return "IGNORED", "주문 없음"
    order = osvc.lock_order(db, state.order_no)
    state = pg.get(payment_key)  # 잠금을 잡은 뒤 다시 조회: 기다리는 사이 PG 상태가 바뀌었을 수 있다
    payment = db.scalar(select(Payment).where(Payment.payment_key == payment_key)
                        .with_for_update().execution_options(populate_existing=True))

    if state.status == "DONE":
        if payment is None:
            if order.status in osvc.BEFORE_PAYMENT and state.amount == order.total_amount:
                if order.status == osvc.PAYMENT_FAILED:
                    osvc.transition(db, order, osvc.PENDING_PAYMENT, f"SYNC:{source}")
                db.add(Payment(order_id=order.id, provider=pg.provider, payment_key=payment_key, status="DONE",
                               amount=state.amount, method="CARD", approved_at=utcnow()))
                osvc.transition(db, order, osvc.PAID, f"SYNC:{source}")
                db.commit()
                return "APPLIED", "누락된 승인을 반영"
            # 주문이 이미 취소·결제된 뒤 도착한 승인 = 고아 승인 → 고객 돈을 돌려준다
            db.rollback()
            pg.cancel(payment_key, state.amount - state.cancelled_amount, "주문 반영 불가 자동 환불")
            return "APPLIED", f"AUTO_REFUND (주문 상태 {order.status})"
        if payment.status == "DONE" and order.status in osvc.BEFORE_PAYMENT:
            osvc.transition(db, order, osvc.PAID, f"SYNC:{source}")
            db.commit()
            return "APPLIED", "주문 상태를 결제 완료로 동기화"
        db.rollback()
        return "IGNORED", "ALREADY_APPLIED"

    if state.status in ("CANCELED", "PARTIAL_CANCELED"):
        db.rollback()
        if payment is None:
            return "IGNORED", "COMPENSATED (망취소·자동환불된 승인)"
        if payment.cancelled_amount != state.cancelled_amount:
            return "FAILED", f"취소 금액 불일치 ours={payment.cancelled_amount} pg={state.cancelled_amount}"
        return "IGNORED", "ALREADY_APPLIED"

    db.rollback()
    return "IGNORED", f"PG 상태 {state.status}"


def toss_reconcile_targets(db: Session, window_minutes: int = 60) -> list[str]:
    """토스 대사 대상: 토스 결제 기록이 있는 주문 + 최근 결제 전 주문(웹훅 없이 승인만 된 경우).
    외부 API라 주문 전체를 조회하면 주문 수만큼 느려진다(Mock은 같은 DB라 전체 조회)."""
    since = utcnow() - timedelta(minutes=window_minutes)
    with_toss = select(Order.order_no).join(Payment, Payment.order_id == Order.id).where(Payment.provider == "TOSS")
    recent = select(Order.order_no).where(Order.status.in_(osvc.BEFORE_PAYMENT), Order.created_at >= since)
    return sorted(set(db.scalars(with_toss).all()) | set(db.scalars(recent).all()))


def reconcile(db: Session, pg: PaymentGateway, order_nos: list[str] | None = None) -> list[dict]:
    """대사: 주문마다 PG 기록을 조회해 sync_from_pg를 적용한다 (웹훅 누락 복구). order_nos가 없으면 전체."""
    results = []
    if order_nos is None:
        order_nos = db.scalars(select(Order.order_no).order_by(Order.id)).all()
    for order_no in order_nos:
        for state in pg.find_by_order(order_no):
            if state.status in ("READY", "ABORTED"):
                continue
            status, note = sync_from_pg(db, pg, state.payment_key, "RECONCILE")
            if status != "IGNORED":
                results.append({"order_no": order_no, "payment_key": state.payment_key, "result": status, "note": note})
    return results
