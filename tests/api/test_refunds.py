"""결제 취소 — 전체·부분 (PAY-04)."""
import concurrent.futures as cf

import pytest

from conftest import assert_error, assert_integrity, paid_order, qa, stock_of

pytestmark = pytest.mark.usefixtures("fresh")


def cancel(client, pk, amount=None, reason="고객 요청"):
    body = {"reason": reason} if amount is None else {"reason": reason, "cancel_amount": amount}
    return client.post(f"/api/payments/{pk}/cancel", json=body)


@pytest.mark.req("PAY-04", "STK-02")
def test_full_cancel_refunds_and_restores_stock(user1):
    before = stock_of("무선 이어폰")
    order, pk = paid_order(user1, {"무선 이어폰": 2})
    r = cancel(user1, pk)
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["cancelled_amount"], r.json()["balance"]) == ("CANCELED", 178000, 0)
    detail = user1.get(f"/api/orders/{order['order_no']}").json()
    assert detail["status"] == "CANCELLED"
    assert detail["history"][-1]["reason"] == "REFUND:178000"
    assert stock_of("무선 이어폰") == before
    assert_integrity()


@pytest.mark.req("PAY-04")
def test_partial_cancels_then_rest(user1):
    order, pk = paid_order(user1, {"무선 이어폰": 1})  # 89,000
    r = cancel(user1, pk, 30000)
    assert (r.json()["status"], r.json()["balance"]) == ("PARTIAL_CANCELED", 59000)
    assert user1.get(f"/api/orders/{order['order_no']}").json()["status"] == "PARTIALLY_CANCELLED"

    r = cancel(user1, pk, 9000)
    assert (r.json()["status"], r.json()["balance"]) == ("PARTIAL_CANCELED", 50000)

    r = cancel(user1, pk)  # 남은 금액 전체
    assert (r.json()["status"], r.json()["cancelled_amount"], r.json()["balance"]) == ("CANCELED", 89000, 0)
    assert user1.get(f"/api/orders/{order['order_no']}").json()["status"] == "CANCELLED"
    assert_integrity()


@pytest.mark.req("PAY-04")
def test_partial_cancel_boundary_exact_balance(user1):
    _, pk = paid_order(user1, {"무선 이어폰": 1})
    body = assert_error(cancel(user1, pk, 89001), 400, "CANCEL_AMOUNT_EXCEEDS_BALANCE")
    assert body["detail"] == {"balance": 89000, "requested": 89001}
    assert cancel(user1, pk, 89000).json()["status"] == "CANCELED"  # 경계: 잔액과 같으면 전체 취소


@pytest.mark.req("PAY-04")
@pytest.mark.parametrize("amount", [0, -1000])
def test_cancel_amount_must_be_positive(user1, amount):
    _, pk = paid_order(user1, {"무선 이어폰": 1})
    assert_error(cancel(user1, pk, amount), 422, "VALIDATION_ERROR")


@pytest.mark.req("PAY-04")
def test_cancel_after_fully_cancelled(user1):
    _, pk = paid_order(user1, {"무선 이어폰": 1})
    cancel(user1, pk)
    assert_error(cancel(user1, pk, 1000), 409, "NOT_CANCELLABLE")


@pytest.mark.req("PAY-04", "ORD-02")
def test_cannot_cancel_after_preparing(user1, admin):
    order, pk = paid_order(user1, {"무선 이어폰": 1})
    admin.patch(f"/api/admin/orders/{order['order_no']}/status", json={"status": "PREPARING"})
    assert_error(cancel(user1, pk), 409, "NOT_CANCELLABLE")


@pytest.mark.req("PAY-04")
def test_concurrent_partial_cancels_cannot_exceed_balance(user1):
    _, pk = paid_order(user1, {"무선 이어폰": 1})  # 89,000
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: cancel(user1, pk, 50000), range(4)))
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 400, 400, 400], [r.text for r in results]
    assert user1.get("/api/orders").json()[0]["status"] == "PARTIALLY_CANCELLED"
    assert_integrity()  # cancelled_amount == 취소 내역 합계 == 50,000


@pytest.mark.req("PAY-04", "CPN-05")
def test_refund_does_not_restore_coupon(user1):
    _, pk = paid_order(user1, {"무선 이어폰": 1}, "PCT10")
    cancel(user1, pk)
    from conftest import fill_cart
    fill_cart(user1, {"무선 이어폰": 1})
    assert_error(user1.post("/api/coupons/validate", json={"code": "PCT10"}), 409, "COUPON_ALREADY_USED")


@pytest.mark.req("SEC-03")
@pytest.mark.security
def test_other_user_cannot_cancel_payment(user1, user2):
    _, pk = paid_order(user1, {"무선 이어폰": 1})
    assert_error(cancel(user2, pk), 404, "NOT_FOUND")
    assert_error(cancel(user2, "mock_does_not_exist"), 404, "NOT_FOUND")


@pytest.mark.req("PAY-04", "AUTH-05")
def test_admin_can_cancel_any_payment(user1, admin):
    order, pk = paid_order(user1, {"무선 이어폰": 1})
    assert cancel(admin, pk, 10000, "관리자 부분환불").status_code == 200
    assert user1.get(f"/api/orders/{order['order_no']}").json()["status"] == "PARTIALLY_CANCELLED"


@pytest.mark.req("QA-07")
def test_integrity_detects_state_mismatch(user1):
    """정합성 검사가 실제로 불일치를 잡는지: 결제는 DONE인데 주문을 강제로 CANCELLED로 만든다."""
    order, _ = paid_order(user1, {"무선 이어폰": 1})
    qa("POST", f"/orders/{order['order_no']}/force-status", json={"status": "CANCELLED"})
    rules = {i["rule"] for i in qa("GET", "/integrity").json()["issues"]}
    assert {"STATE_MISMATCH", "INT-06"} <= rules
