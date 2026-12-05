"""주문 상태 전이표 전 칸 검증 (docs/04_STATE_MACHINE.md). 8 × 8 = 64 케이스."""
import pytest

from conftest import assert_error, assert_integrity, place_order, qa, stock_of

pytestmark = pytest.mark.usefixtures("fresh")

S = ["PENDING_PAYMENT", "PAYMENT_FAILED", "PAID", "PARTIALLY_CANCELLED",
     "PREPARING", "SHIPPED", "DELIVERED", "CANCELLED"]

# 문서의 전이표를 테스트 쪽에 따로 적는다 (구현의 ALLOWED를 import하지 않음 — 같은 실수를 복사하지 않기 위해)
ALLOWED = {
    ("PENDING_PAYMENT", "PAYMENT_FAILED"), ("PENDING_PAYMENT", "PAID"), ("PENDING_PAYMENT", "CANCELLED"),
    ("PAYMENT_FAILED", "PENDING_PAYMENT"), ("PAYMENT_FAILED", "CANCELLED"),
    ("PAID", "PARTIALLY_CANCELLED"), ("PAID", "PREPARING"), ("PAID", "CANCELLED"),
    ("PARTIALLY_CANCELLED", "PARTIALLY_CANCELLED"), ("PARTIALLY_CANCELLED", "PREPARING"),
    ("PARTIALLY_CANCELLED", "CANCELLED"),
    ("PREPARING", "SHIPPED"), ("SHIPPED", "DELIVERED"),
}


@pytest.mark.req("ORD-02")
@pytest.mark.parametrize("to", S)
@pytest.mark.parametrize("frm", S)
def test_transition_table(user1, frm, to):
    order_no = place_order(user1, {"USB-C 충전기": 1})["order_no"]
    qa("POST", f"/orders/{order_no}/force-status", json={"status": frm})

    r = qa("POST", f"/orders/{order_no}/transition", json={"status": to})
    if (frm, to) in ALLOWED:
        assert r.status_code == 200, r.text
        assert r.json()["status"] == to
    else:
        body = assert_error(r, 409, "INVALID_STATE_TRANSITION")
        assert body["detail"]["from"] == frm and body["detail"]["to"] == to
        assert user1.get(f"/api/orders/{order_no}").json()["status"] == frm  # 상태 불변


@pytest.mark.req("ORD-02", "STK-02")
def test_cancel_after_payment_releases_stock(user1):
    before = stock_of("무선 이어폰")
    order_no = place_order(user1, {"무선 이어폰": 2})["order_no"]
    qa("POST", f"/orders/{order_no}/transition", json={"status": "PAID"})
    qa("POST", f"/orders/{order_no}/transition", json={"status": "CANCELLED"})
    assert stock_of("무선 이어폰") == before
    assert_integrity()


@pytest.mark.req("SHIP-01")
def test_admin_shipping_flow(user1, admin):
    order_no = place_order(user1, {"무선 이어폰": 1})["order_no"]
    qa("POST", f"/orders/{order_no}/transition", json={"status": "PAID"})
    for status in ["PREPARING", "SHIPPED", "DELIVERED"]:
        r = admin.patch(f"/api/admin/orders/{order_no}/status", json={"status": status, "reason": "test"})
        assert r.status_code == 200 and r.json()["status"] == status
    history = user1.get(f"/api/orders/{order_no}").json()["history"]
    assert [h["to_status"] for h in history] == ["PENDING_PAYMENT", "PAID", "PREPARING", "SHIPPED", "DELIVERED"]
    assert history[-1]["reason"] == "ADMIN:test"


@pytest.mark.req("SHIP-01")
def test_admin_cannot_skip_shipping_steps(user1, admin):
    order_no = place_order(user1, {"무선 이어폰": 1})["order_no"]
    qa("POST", f"/orders/{order_no}/transition", json={"status": "PAID"})
    assert_error(admin.patch(f"/api/admin/orders/{order_no}/status", json={"status": "SHIPPED"}),
                 409, "INVALID_STATE_TRANSITION")


@pytest.mark.req("SHIP-01")
@pytest.mark.parametrize("status", ["PAID", "CANCELLED", "PENDING_PAYMENT", "WHATEVER"])
def test_admin_cannot_set_payment_states(user1, admin, status):
    order_no = place_order(user1, {"무선 이어폰": 1})["order_no"]
    assert_error(admin.patch(f"/api/admin/orders/{order_no}/status", json={"status": status}),
                 400, "STATUS_NOT_ALLOWED_FOR_ADMIN")


@pytest.mark.req("AUTH-05")
def test_customer_cannot_use_admin_order_api(user1):
    order_no = place_order(user1, {"무선 이어폰": 1})["order_no"]
    assert_error(user1.patch(f"/api/admin/orders/{order_no}/status", json={"status": "PREPARING"}), 403)
    assert_error(user1.get("/api/admin/orders"), 403)


def test_admin_order_list_filter(user1, admin):
    a = place_order(user1, {"무선 이어폰": 1})["order_no"]
    b = place_order(user1, {"무선 이어폰": 1})["order_no"]
    user1.post(f"/api/orders/{a}/cancel")
    assert [o["order_no"] for o in admin.get("/api/admin/orders", params={"status": "CANCELLED"}).json()] == [a]
    assert [o["order_no"] for o in admin.get("/api/admin/orders", params={"status": "PENDING_PAYMENT"}).json()] == [b]
