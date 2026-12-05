"""자체 Mock PG. 실제 PG처럼 '결제창 인증 → 승인 → 취소 → 웹훅' 흐름과 PG 쪽 검증을 흉내낸다.

결제창(checkout)에서 고른 scenario로 승인 결과를 정한다:
  SUCCESS · REJECT_CARD_PAYMENT(카드 거절) · INSUFFICIENT_BALANCE(잔액 부족)
장애 주입 훅: payment.decline, webhook.duplicate / drop / delay
"""
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
import urllib.request

from sqlalchemy import select

from .. import faults
from ..config import settings
from ..db import SessionLocal
from ..models import MockPgTransaction
from .base import PgApproval, PgCancelResult, PgError, PgPaymentState

log = logging.getLogger("app.mock_pg")
SCENARIOS = {"SUCCESS", "REJECT_CARD_PAYMENT", "INSUFFICIENT_BALANCE"}
DECLINE_MESSAGES = {"REJECT_CARD_PAYMENT": "카드사에서 결제를 거절했습니다", "INSUFFICIENT_BALANCE": "잔액이 부족합니다",
                    "EXCEED_MAX_AMOUNT": "결제 한도를 초과했습니다"}


def checkout(order_no: str, amount: int, scenario: str) -> dict:
    """결제창 인증 완료를 흉내낸다 → 토스 successUrl 쿼리와 같은 값(paymentKey, orderId, amount)을 돌려준다."""
    key = f"mock_{secrets.token_urlsafe(18)}"
    with SessionLocal() as db:
        db.add(MockPgTransaction(payment_key=key, order_no=order_no, amount=amount, scenario=scenario, status="READY"))
        db.commit()
    return {"payment_key": key, "order_no": order_no, "amount": amount}


def sign(body: bytes) -> str:
    return hmac.new(settings.mock_pg_webhook_secret.encode(), body, hashlib.sha256).hexdigest()


def _state(tx: MockPgTransaction) -> PgPaymentState:
    return PgPaymentState(tx.payment_key, tx.order_no, tx.status, tx.amount, tx.cancelled_amount)


def send_webhook(tx: MockPgTransaction) -> None:
    """상태 변경 웹훅을 별도 스레드로 보낸다. 장애 주입: 누락 / 지연 / 중복."""
    if not settings.mock_pg_webhook_url or faults.enabled("webhook.drop"):
        return
    event = {"event_id": f"evt_{secrets.token_hex(10)}", "event_type": "PAYMENT_STATUS_CHANGED",
             "data": {"payment_key": tx.payment_key, "order_no": tx.order_no, "status": tx.status,
                      "amount": tx.amount, "cancelled_amount": tx.cancelled_amount}}
    delay = (faults.active("webhook.delay") or {}).get("delay_ms", 0) / 1000
    times = (faults.active("webhook.duplicate") or {}).get("times", 1)

    def deliver():
        time.sleep(delay)
        body = json.dumps(event).encode()
        for _ in range(times):
            req = urllib.request.Request(settings.mock_pg_webhook_url, data=body, method="POST",
                                         headers={"Content-Type": "application/json", "X-Mock-Signature": sign(body)})
            try:
                # URL은 사용자 입력이 아니라 설정값이고, config에서 http(s)만 허용하도록 검증한다
                urllib.request.urlopen(req, timeout=10).read()  # nosec B310
            except Exception as e:  # 실제 PG는 재시도하지만 Mock은 기록만 (누락 시 대사로 복구)
                log.warning("webhook delivery failed: %s", e)

    threading.Thread(target=deliver, daemon=True).start()


class MockPG:
    provider = "MOCK"

    # PG는 별도 시스템이므로 우리 요청 트랜잭션과 다른 세션(연결)을 쓴다.
    def confirm(self, payment_key: str, order_no: str, amount: int) -> PgApproval:
        with SessionLocal() as db:
            tx = db.scalar(select(MockPgTransaction).where(MockPgTransaction.payment_key == payment_key).with_for_update())
            if tx is None or tx.order_no != order_no:
                raise PgError("NOT_FOUND_PAYMENT", "존재하지 않는 결제입니다")
            if tx.status != "READY":
                raise PgError("ALREADY_PROCESSED_PAYMENT", "이미 처리된 결제입니다")
            if tx.amount != amount:  # PG도 인증 금액과 승인 요청 금액을 비교한다
                raise PgError("INVALID_REQUEST", "결제 금액이 인증 금액과 다릅니다")
            forced = faults.active("payment.decline")
            decline = forced["code"] if forced else (None if tx.scenario == "SUCCESS" else tx.scenario)
            if decline:
                tx.status = "ABORTED"
                db.commit()
                raise PgError(decline, DECLINE_MESSAGES.get(decline, "결제가 거절되었습니다"))
            tx.status = "DONE"
            db.commit()
            send_webhook(tx)
            return PgApproval(payment_key=payment_key, order_no=order_no, amount=amount, method="CARD")

    def cancel(self, payment_key: str, amount: int, reason: str) -> PgCancelResult:
        with SessionLocal() as db:
            tx = db.scalar(select(MockPgTransaction).where(MockPgTransaction.payment_key == payment_key).with_for_update())
            if tx is None:
                raise PgError("NOT_FOUND_PAYMENT", "존재하지 않는 결제입니다")
            if tx.status not in ("DONE", "PARTIAL_CANCELED"):
                raise PgError("NOT_CANCELABLE_PAYMENT", "취소할 수 없는 결제입니다")
            balance = tx.amount - tx.cancelled_amount
            if amount > balance:  # PG 쪽에서도 잔액 초과 취소를 막는다 (우리 검증이 뚫려도 2차 방어)
                raise PgError("NOT_CANCELABLE_AMOUNT", "취소 가능 금액을 초과했습니다")
            tx.cancelled_amount += amount
            tx.status = "CANCELED" if tx.cancelled_amount == tx.amount else "PARTIAL_CANCELED"
            db.commit()
            send_webhook(tx)
            return PgCancelResult(transaction_key=f"mocktx_{secrets.token_hex(8)}",
                                  cancelled_amount=amount, balance=tx.amount - tx.cancelled_amount)

    def get(self, payment_key: str) -> PgPaymentState | None:
        with SessionLocal() as db:
            tx = db.scalar(select(MockPgTransaction).where(MockPgTransaction.payment_key == payment_key))
            return _state(tx) if tx else None

    def find_by_order(self, order_no: str) -> list[PgPaymentState]:
        with SessionLocal() as db:
            rows = db.scalars(select(MockPgTransaction).where(MockPgTransaction.order_no == order_no)
                              .order_by(MockPgTransaction.id)).all()
            return [_state(t) for t in rows]


def get_gateway():
    if settings.pg_provider == "mock":
        return MockPG()
    raise RuntimeError(f"지원하지 않는 PG_PROVIDER: {settings.pg_provider} (toss는 4단계)")
