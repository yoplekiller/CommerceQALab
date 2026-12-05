"""결제 승인 (PAY-02, PAY-03, SEC-04) — Mock PG."""
import concurrent.futures as cf
import uuid

import pytest

from conftest import (assert_error, assert_integrity, checkout, confirm, pay, place_order, qa, stock_of)

pytestmark = pytest.mark.usefixtures("fresh")


def order_status(client, order_no):
    return client.get(f"/api/orders/{order_no}").json()


@pytest.mark.req("PAY-01")
def test_payment_success_marks_order_paid(user1):
    order = place_order(user1, {"무선 이어폰": 1}, "PCT10")
    r = pay(user1, order)
    assert r.status_code == 200
    p = r.json()
    assert (p["status"], p["amount"], p["balance"], p["provider"], p["method"]) == ("DONE", 80100, 80100, "MOCK", "CARD")
    assert p["approved_at"]

    detail = order_status(user1, order["order_no"])
    assert detail["status"] == "PAID"
    assert detail["history"][-1]["reason"] == "PAYMENT_APPROVED"
    assert [x["payment_key"] for x in detail["payments"]] == [p["payment_key"]]
    assert_integrity()


@pytest.mark.req("PAY-06", "SEC-05")
@pytest.mark.security
def test_payment_response_has_no_card_data(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    body = pay(user1, order).text.lower()
    for word in ["card_number", "cardnumber", "cvc", "expiry"]:
        assert word not in body


@pytest.mark.req("PAY-03")
def test_idempotency_key_required(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    r = user1.post("/api/payments/confirm", json={"payment_key": pk, "order_no": order["order_no"], "amount": order["total_amount"]})
    assert_error(r, 400, "IDEMPOTENCY_KEY_REQUIRED")
    assert order_status(user1, order["order_no"])["status"] == "PENDING_PAYMENT"


@pytest.mark.req("PAY-02", "SEC-04")
@pytest.mark.security
@pytest.mark.parametrize("pg_amount, sent_amount", [
    (89000, 100),   # 정상 인증 후 승인 요청 금액만 변조
    (100, 100),     # 결제창 단계부터 100원으로 변조 (PG 인증 금액과 요청은 일치)
    (89000, 89001),
])
def test_amount_tampering_rejected_before_pg(user1, pg_amount, sent_amount):
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], pg_amount)
    assert_error(confirm(user1, pk, order["order_no"], sent_amount), 400, "AMOUNT_MISMATCH")
    detail = order_status(user1, order["order_no"])
    assert detail["status"] == "PENDING_PAYMENT" and detail["payments"] == []
    # 이후 정상 금액으로는 결제할 수 있어야 한다
    assert pay(user1, order).status_code == 200


@pytest.mark.req("PAY-01", "ORD-02")
@pytest.mark.parametrize("scenario", ["REJECT_CARD_PAYMENT", "INSUFFICIENT_BALANCE"])
def test_declined_payment_then_retry_succeeds(user1, scenario):
    order = place_order(user1, {"무선 이어폰": 1})
    body = assert_error(pay(user1, order, scenario), 400, "PAYMENT_DECLINED")
    assert body["detail"] == {"pg_code": scenario}
    detail = order_status(user1, order["order_no"])
    assert detail["status"] == "PAYMENT_FAILED"
    assert detail["payments"][0]["status"] == "ABORTED" and detail["payments"][0]["failure_code"] == scenario

    assert pay(user1, order).status_code == 200
    reasons = [(h["to_status"], h["reason"]) for h in order_status(user1, order["order_no"])["history"]]
    assert reasons[-3:] == [("PAYMENT_FAILED", scenario), ("PENDING_PAYMENT", "PAYMENT_RETRY"), ("PAID", "PAYMENT_APPROVED")]
    assert_integrity()


@pytest.mark.req("PAY-03")
def test_same_idempotency_key_replays_response(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    key = f"idem-{uuid.uuid4().hex}"
    first = confirm(user1, pk, order["order_no"], order["total_amount"], key)
    second = confirm(user1, pk, order["order_no"], order["total_amount"], key)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert second.headers.get("idempotent-replayed") == "true"
    assert len(order_status(user1, order["order_no"])["payments"]) == 1


@pytest.mark.req("PAY-03")
def test_declined_result_is_also_replayed(user1):
    # 실패 응답도 저장된다: 같은 키로 재시도하면 같은 실패(새 승인 시도 없음)
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"], "REJECT_CARD_PAYMENT")
    key = f"idem-{uuid.uuid4().hex}"
    a = confirm(user1, pk, order["order_no"], order["total_amount"], key)
    b = confirm(user1, pk, order["order_no"], order["total_amount"], key)
    assert a.status_code == b.status_code == 400 and a.json() == b.json()
    assert len(order_status(user1, order["order_no"])["payments"]) == 1


@pytest.mark.req("PAY-03")
def test_same_key_with_different_body_rejected(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    key = f"idem-{uuid.uuid4().hex}"
    confirm(user1, pk, order["order_no"], order["total_amount"], key)
    assert_error(confirm(user1, pk, order["order_no"], order["total_amount"] - 1, key), 422, "IDEMPOTENCY_KEY_REUSED")


@pytest.mark.req("PAY-03")
def test_concurrent_confirm_same_key_single_payment(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    key = f"idem-{uuid.uuid4().hex}"
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: confirm(user1, pk, order["order_no"], order["total_amount"], key), range(6)))
    codes = [r.status_code for r in results]
    assert set(codes) <= {200, 409} and 200 in codes, [r.text for r in results]
    assert all(r.json()["code"] == "IDEMPOTENCY_IN_PROGRESS" for r in results if r.status_code == 409)
    assert len(order_status(user1, order["order_no"])["payments"]) == 1
    assert_integrity()


@pytest.mark.req("PAY-03")
def test_concurrent_confirm_different_keys_single_payment(user1):
    # 다른 탭에서 각각 결제창을 열고 동시에 승인 → 주문 잠금으로 결제 1건만
    order = place_order(user1, {"무선 이어폰": 1})
    keys = [checkout(order["order_no"], order["total_amount"]) for _ in range(5)]
    with cf.ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda pk: confirm(user1, pk, order["order_no"], order["total_amount"]), keys))
    codes = sorted(r.status_code for r in results)
    assert codes == [200] + [409] * 4, [r.text for r in results]
    assert all(r.json()["code"] == "ALREADY_PAID" for r in results if r.status_code == 409)
    assert len(order_status(user1, order["order_no"])["payments"]) == 1
    assert_integrity()


@pytest.mark.req("PAY-01", "ORD-03")
def test_expired_or_cancelled_order_cannot_be_paid(user1):
    expired = place_order(user1, {"무선 이어폰": 1})
    qa("POST", f"/orders/{expired['order_no']}/expire-now")
    assert_error(pay(user1, expired), 409, "ORDER_EXPIRED")

    cancelled = place_order(user1, {"무선 이어폰": 1})
    user1.post(f"/api/orders/{cancelled['order_no']}/cancel")
    assert_error(pay(user1, cancelled), 409, "ORDER_NOT_PAYABLE")


@pytest.mark.req("PAY-01")
def test_already_paid_order(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    assert pay(user1, order).status_code == 200
    assert_error(pay(user1, order), 409, "ALREADY_PAID")


@pytest.mark.req("PAY-01")
def test_payment_key_of_other_order_rejected_by_pg(user1):
    a = place_order(user1, {"무선 이어폰": 1})
    b = place_order(user1, {"무선 이어폰": 1})
    pk_for_a = checkout(a["order_no"], a["total_amount"])
    body = assert_error(confirm(user1, pk_for_a, b["order_no"], b["total_amount"]), 400, "PG_ERROR")
    assert body["detail"]["pg_code"] == "NOT_FOUND_PAYMENT"
    assert order_status(user1, b["order_no"])["status"] == "PENDING_PAYMENT"  # 잘못된 키는 주문 상태를 바꾸지 않는다


@pytest.mark.req("SEC-03")
@pytest.mark.security
def test_cannot_pay_other_users_order(user1, user2):
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    assert_error(confirm(user2, pk, order["order_no"], order["total_amount"]), 404, "NOT_FOUND")


@pytest.mark.req("PAY-01", "ORD-03")
def test_payment_vs_expiry_race(user1):
    """결제 승인과 만료 배치가 동시에 → 둘 중 하나만 이기고 재고·결제가 일관돼야 한다."""
    before = stock_of("무선 이어폰")
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    qa("POST", f"/orders/{order['order_no']}/expire-now")
    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(confirm, user1, pk, order["order_no"], order["total_amount"])
        f2 = pool.submit(qa, "POST", "/jobs/expire-orders")
        r = f1.result(); f2.result()
    # 기한이 이미 지났으므로 승인은 거절되어야 한다 (만료 배치가 먼저든 승인 검사가 먼저든)
    assert r.status_code == 409 and r.json()["code"] in {"ORDER_EXPIRED", "ORDER_NOT_PAYABLE"}
    qa("POST", "/jobs/expire-orders")
    assert order_status(user1, order["order_no"])["status"] == "CANCELLED"
    assert stock_of("무선 이어폰") == before
    assert_integrity()
