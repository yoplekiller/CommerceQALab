"""PG 어댑터 인터페이스 (PAY-01). MockPG / TossPG(4단계)가 같은 계약을 구현한다."""
from dataclasses import dataclass
from typing import Protocol


class PgError(Exception):
    """PG가 거절·오류를 반환했다. code는 토스페이먼츠 에러 코드 이름을 따른다."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# 고객의 결제수단 문제 → 주문을 PAYMENT_FAILED로. 그 외 PG 오류는 요청 오류로 보고 주문 상태를 바꾸지 않는다.
DECLINE_CODES = {"REJECT_CARD_PAYMENT", "INSUFFICIENT_BALANCE", "EXCEED_MAX_AMOUNT"}


@dataclass
class PgApproval:
    payment_key: str
    order_no: str
    amount: int
    method: str


@dataclass
class PgCancelResult:
    transaction_key: str
    cancelled_amount: int  # 이번 취소 금액
    balance: int  # 취소 후 남은 금액


@dataclass
class PgPaymentState:
    """PG가 알고 있는 결제의 현재 상태 (웹훅·대사에서 '진실'로 사용)."""
    payment_key: str
    order_no: str
    status: str  # READY | DONE | ABORTED | PARTIAL_CANCELED | CANCELED
    amount: int
    cancelled_amount: int


class PaymentGateway(Protocol):
    provider: str

    def confirm(self, payment_key: str, order_no: str, amount: int) -> PgApproval: ...

    def cancel(self, payment_key: str, amount: int, reason: str) -> PgCancelResult: ...

    def get(self, payment_key: str) -> PgPaymentState | None: ...

    def find_by_order(self, order_no: str) -> list[PgPaymentState]: ...
