"""TossPG 단위 테스트 — 가짜 HTTP(transport)만 쓴다. 네트워크·키 없음.

실제 토스 Sandbox 호출은 tests/api/test_toss_sandbox.py (TOSS_SECRET_KEY 있을 때만 실행).
"""
import base64
import hashlib
import hmac
import json

import pytest

from app.payments.base import PgError
from app.payments.toss_pg import TossPG, verify_webhook_signature

SECRET = "test_sk_FAKEKEYFORUNITTESTONLY00"


def payment(status="DONE", total=10000, balance=None, order="ORD-20261207-ABCDE12345", key="tgen_123", cancels=None):
    return {"paymentKey": key, "orderId": order, "status": status, "method": "카드", "totalAmount": total,
            "balanceAmount": total if balance is None else balance, "cancels": cancels}


class FakeHttp:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": json.loads(body) if body else None})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        status, payload = r
        return status, json.dumps(payload).encode()


def pg(*responses):
    http = FakeHttp(*responses)
    return TossPG(secret_key=SECRET, transport=http, base_url="https://api.example.test"), http


def test_requires_secret_key():
    with pytest.raises(RuntimeError, match="TOSS_SECRET_KEY"):
        TossPG(secret_key="")


def test_confirm_request_shape_basic_auth_and_idempotency():
    toss, http = pg((200, payment()))
    a = toss.confirm("tgen_123", "ORD-20261207-ABCDE12345", 10000)
    assert (a.payment_key, a.amount) == ("tgen_123", 10000)
    c = http.calls[0]
    assert (c["method"], c["url"]) == ("POST", "https://api.example.test/v1/payments/confirm")
    assert c["body"] == {"paymentKey": "tgen_123", "orderId": "ORD-20261207-ABCDE12345", "amount": 10000}
    # 시크릿키 뒤에 콜론을 붙여 base64 (문서: 콜론 빠뜨리면 INCORRECT_BASIC_AUTH_FORMAT)
    assert c["headers"]["Authorization"] == "Basic " + base64.b64encode(f"{SECRET}:".encode()).decode()
    assert c["headers"]["Idempotency-Key"] == "confirm-tgen_123"


def test_confirm_error_maps_toss_code():
    toss, _ = pg((400, {"code": "REJECT_CARD_PAYMENT", "message": "한도초과 혹은 잔액부족"}))
    with pytest.raises(PgError) as e:
        toss.confirm("k", "ORD-20261207-ABCDE12345", 10000)
    assert e.value.code == "REJECT_CARD_PAYMENT"


@pytest.mark.parametrize("resp", [payment(total=9000), payment(order="ORD-OTHER-000001"), payment(status="IN_PROGRESS")])
def test_confirm_refuses_response_that_differs_from_request(resp):
    toss, _ = pg((200, resp))
    with pytest.raises(PgError):
        toss.confirm("tgen_123", "ORD-20261207-ABCDE12345", 10000)


def test_network_failure_is_pg_error_without_secret():
    toss, _ = pg(TimeoutError("timed out " + SECRET))
    with pytest.raises(PgError) as e:
        toss.confirm("k", "ORD-20261207-ABCDE12345", 10000)
    assert e.value.code == "PG_UNAVAILABLE" and SECRET not in e.value.message


def test_partial_cancel_uses_balance_in_idempotency_key_and_reads_last_cancel():
    after = payment(status="PARTIAL_CANCELED", balance=7000,
                    cancels=[{"transactionKey": "tx1", "cancelAmount": 3000}])
    toss, http = pg((200, payment()), (200, after))
    r = toss.cancel("tgen_123", 3000, "고객 요청")
    assert (r.transaction_key, r.cancelled_amount, r.balance) == ("tx1", 3000, 7000)
    post = http.calls[1]
    assert post["url"].endswith("/v1/payments/tgen_123/cancel")
    assert post["body"] == {"cancelReason": "고객 요청", "cancelAmount": 3000}
    assert post["headers"]["Idempotency-Key"] == "cancel-tgen_123-10000-3000"


def test_second_partial_cancel_gets_a_different_key():
    first = payment(status="PARTIAL_CANCELED", balance=7000)
    after = payment(status="PARTIAL_CANCELED", balance=4000,
                    cancels=[{"transactionKey": "tx1", "cancelAmount": 3000}, {"transactionKey": "tx2", "cancelAmount": 3000}])
    toss, http = pg((200, first), (200, after))
    r = toss.cancel("tgen_123", 3000, "r")
    assert r.transaction_key == "tx2" and r.balance == 4000
    assert http.calls[1]["headers"]["Idempotency-Key"] == "cancel-tgen_123-7000-3000"


def test_full_cancel_balance_zero():
    after = payment(status="CANCELED", balance=0, cancels=[{"transactionKey": "tx1", "cancelAmount": 10000}])
    toss, _ = pg((200, payment()), (200, after))
    assert toss.cancel("tgen_123", 10000, "r").balance == 0


def test_get_maps_state_and_not_found_is_none():
    toss, _ = pg((200, payment(status="PARTIAL_CANCELED", balance=6000)), (404, {"code": "NOT_FOUND_PAYMENT", "message": "x"}))
    s = toss.get("tgen_123")
    assert (s.status, s.amount, s.cancelled_amount, s.order_no) == ("PARTIAL_CANCELED", 10000, 4000, "ORD-20261207-ABCDE12345")
    assert toss.get("nope") is None


def test_find_by_order():
    toss, http = pg((200, payment()), (404, {"code": "NOT_FOUND_PAYMENT", "message": "x"}))
    assert [s.payment_key for s in toss.find_by_order("ORD-20261207-ABCDE12345")] == ["tgen_123"]
    assert http.calls[0]["url"].endswith("/v1/payments/orders/ORD-20261207-ABCDE12345")
    assert toss.find_by_order("ORD-NONE-000000") == []


def test_other_errors_on_get_are_raised_not_hidden():
    toss, _ = pg((401, {"code": "UNAUTHORIZED_KEY", "message": "x"}))
    with pytest.raises(PgError):
        toss.get("k")


def _sign(key, body, t):
    return "v1:" + base64.b64encode(hmac.new(key.encode(), body + b":" + t.encode(), hashlib.sha256).digest()).decode()


def test_webhook_signature():
    key, body, t = "a" * 64, b'{"eventType":"PAYMENT_STATUS_CHANGED"}', "2026-12-07T12:00:00.000000"
    good = _sign(key, body, t)
    assert verify_webhook_signature(body, t, good, key)
    assert verify_webhook_signature(body, t, "v1:AAAA," + good, key)  # 서명 여러 개 중 하나
    assert not verify_webhook_signature(body + b" ", t, good, key)  # 본문 변조
    assert not verify_webhook_signature(body, "2026-12-07T12:00:01.000000", good, key)  # 시각 변조
    assert not verify_webhook_signature(body, t, good, "b" * 64)  # 다른 키
    assert not verify_webhook_signature(body, t, good, "")  # 키 미설정이면 항상 실패
    assert not verify_webhook_signature(body, t, "v1:not-base64!!", key)


def test_unconfigured_toss_fails_only_when_called(monkeypatch):
    # 고르는 시점엔 실패하지 않아야 결제 존재·소유자·금액 검사가 먼저 돈다 (2026-12-07 CI에서 발견)
    from app.config import settings
    from app.payments import gateway

    monkeypatch.setattr(settings, "toss_secret_key", "")
    pg = gateway.gateway_for_key("tgen_123")
    assert pg.provider == "TOSS" and not gateway.toss_enabled()
    with pytest.raises(PgError) as e:
        pg.cancel("tgen_123", 1000, "r")
    assert e.value.code == "TOSS_NOT_CONFIGURED"
    assert gateway.gateway_for_key("mock_abc").provider == "MOCK"
