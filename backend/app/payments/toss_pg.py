"""토스페이먼츠 Sandbox 연동 (PAY-01, 4단계). MockPG와 같은 PaymentGateway 계약을 구현한다.

테스트 키(test_sk_)로 호출하면 승인은 가상으로 이뤄지고 돈은 빠져나가지 않는다.
API 근거 (2026-12-07 공식 문서 재확인, docs/changes/2026-12-07_phase4_toss-sandbox.md):
  승인 POST /v1/payments/confirm {paymentKey, orderId, amount}
  취소 POST /v1/payments/{paymentKey}/cancel {cancelReason, cancelAmount?}
  조회 GET  /v1/payments/{paymentKey},  GET /v1/payments/orders/{orderId}
  인증 Basic base64("{시크릿키}:"), 모든 POST에 Idempotency-Key (15일 유효)

시크릿 키는 이 모듈 밖으로 나가지 않는다: 로그·예외 메시지·응답에 넣지 않는다.
"""
import base64
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from ..config import settings
from .base import PgApproval, PgCancelResult, PgError, PgPaymentState

log = logging.getLogger("app.toss_pg")
TIMEOUT_SECONDS = 15

# (method, url, headers, body bytes | None) → (HTTP 상태, 응답 본문 bytes). 테스트에서 가짜로 바꾼다.
Transport = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


def _urllib_transport(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        # URL은 설정값(toss_api_base, https만 허용) + 고정 경로 → Bandit B310 검토 완료
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as res:  # nosec B310
            return res.status, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _state(p: dict) -> PgPaymentState:
    total = int(p.get("totalAmount") or 0)
    balance = int(p.get("balanceAmount") if p.get("balanceAmount") is not None else total)
    return PgPaymentState(payment_key=p["paymentKey"], order_no=p["orderId"], status=p["status"],
                          amount=total, cancelled_amount=total - balance)


class TossPG:
    provider = "TOSS"

    def __init__(self, secret_key: str | None = None, transport: Transport | None = None, base_url: str | None = None):
        key = secret_key if secret_key is not None else settings.toss_secret_key
        if not key:
            raise RuntimeError("TOSS_SECRET_KEY가 설정되지 않았습니다 (.env)")
        self._auth = "Basic " + base64.b64encode(f"{key}:".encode()).decode()
        self._send = transport or _urllib_transport
        self._base = (base_url or settings.toss_api_base).rstrip("/")

    def _call(self, method: str, path: str, body: dict | None = None, idempotency_key: str | None = None) -> dict:
        headers = {"Authorization": self._auth, "Content-Type": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        data = json.dumps(body).encode() if body is not None else None
        try:
            status, raw = self._send(method, self._base + path, headers, data)
        except Exception as e:  # 타임아웃·연결 실패: PG 쪽 결과를 모름 → 주문은 그대로 두고 대사가 복구
            # 경로에 결제 키가 들어 있다 → 어떤 호출인지만 남긴다
            action = "confirm" if path.endswith("/confirm") else "cancel" if path.endswith("/cancel") else "get"
            log.warning("toss %s %s 연결 실패: %s", method, action, type(e).__name__)
            raise PgError("PG_UNAVAILABLE", "결제사와 통신하지 못했습니다. 잠시 후 주문 상태를 확인해 주세요") from e
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            payload = {}
        if 200 <= status < 300:
            return payload
        raise PgError(str(payload.get("code") or f"HTTP_{status}"), str(payload.get("message") or "결제사 오류"))

    def confirm(self, payment_key: str, order_no: str, amount: int) -> PgApproval:
        p = self._call("POST", "/v1/payments/confirm",
                       {"paymentKey": payment_key, "orderId": order_no, "amount": amount},
                       idempotency_key=f"confirm-{payment_key}")
        if p.get("status") != "DONE":
            raise PgError(f"UNEXPECTED_STATUS_{p.get('status')}", "결제가 완료 상태가 아닙니다")
        if int(p.get("totalAmount") or -1) != amount or p.get("orderId") != order_no:
            # 우리가 보낸 값과 PG 응답이 다르면 반영하지 않는다(대사로 확인) — PG 응답도 믿기 전에 확인
            raise PgError("APPROVAL_MISMATCH", "결제사 승인 결과가 요청과 다릅니다")
        return PgApproval(payment_key=p["paymentKey"], order_no=p["orderId"], amount=int(p["totalAmount"]),
                          method=str(p.get("method") or "CARD"))

    def cancel(self, payment_key: str, amount: int, reason: str) -> PgCancelResult:
        before = self.get(payment_key)
        if before is None:
            raise PgError("NOT_FOUND_PAYMENT", "존재하지 않는 결제입니다")
        # 같은 취소의 재시도는 같은 키(이전 잔액+금액이 같음), 다음 부분 취소는 잔액이 달라 새 키
        balance = before.amount - before.cancelled_amount
        p = self._call("POST", f"/v1/payments/{urllib.parse.quote(payment_key, safe='')}/cancel",
                       {"cancelReason": reason[:200], "cancelAmount": amount},
                       idempotency_key=f"cancel-{payment_key}-{balance}-{amount}")
        cancels = p.get("cancels") or []
        last = cancels[-1] if cancels else {}
        return PgCancelResult(transaction_key=str(last.get("transactionKey") or ""),
                              cancelled_amount=int(last.get("cancelAmount") or amount),
                              balance=int(p.get("balanceAmount") or 0))

    def get(self, payment_key: str) -> PgPaymentState | None:
        try:
            return _state(self._call("GET", f"/v1/payments/{urllib.parse.quote(payment_key, safe='')}"))
        except PgError as e:
            if e.code == "NOT_FOUND_PAYMENT":
                return None
            raise

    def find_by_order(self, order_no: str) -> list[PgPaymentState]:
        try:
            return [_state(self._call("GET", f"/v1/payments/orders/{urllib.parse.quote(order_no, safe='')}"))]
        except PgError as e:
            if e.code == "NOT_FOUND_PAYMENT":
                return []
            raise


def verify_webhook_signature(payload: bytes, transmission_time: str, signature_header: str, security_key: str) -> bool:
    """토스 웹훅 서명: HMAC-SHA256(보안키, "{본문}:{전송시각}") == 헤더 'v1:<base64>' 중 하나. 서명은 여러 개일 수 있다."""
    if not (security_key and transmission_time and signature_header):
        return False
    expected = hmac.new(security_key.encode(), payload + b":" + transmission_time.encode(), hashlib.sha256).digest()
    for part in signature_header.split(","):
        part = part.strip()
        if not part.startswith("v1:"):
            continue
        try:
            got = base64.b64decode(part[3:], validate=True)
        except ValueError:
            continue
        if hmac.compare_digest(got, expected):
            return True
    return False
