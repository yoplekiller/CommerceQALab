from datetime import datetime

import pytest

from conftest import (Client, assert_error, assert_integrity, fill_cart, place_order, product_id, qa,
                      stock_of)

pytestmark = pytest.mark.usefixtures("fresh")


@pytest.mark.req("ORD-01", "STK-02")
def test_create_order_reserves_stock_and_clears_cart(user1):
    before = stock_of("무선 이어폰")
    order = place_order(user1, {"무선 이어폰": 2, "USB-C 충전기": 1})

    assert order["status"] == "PENDING_PAYMENT"
    assert order["order_no"].startswith("ORD-")
    assert (order["items_amount"], order["discount_amount"], order["total_amount"]) == (203000, 0, 203000)
    assert {(i["product_name"], i["unit_price"], i["quantity"]) for i in order["items"]} == {
        ("무선 이어폰", 89000, 2), ("USB-C 충전기", 25000, 1)}

    assert stock_of("무선 이어폰") == before - 2
    assert user1.get("/api/cart").json()["items"] == []
    moves = qa("GET", f"/stock-movements/{product_id('무선 이어폰')}").json()
    assert moves[-1] == {"delta": -2, "reason": "RESERVE", "order_id": 1, "memo": None}
    assert_integrity()


@pytest.mark.req("ORD-03")
def test_payment_deadline_is_five_minutes(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    created = datetime.fromisoformat(order["created_at"])
    expires = datetime.fromisoformat(order["expires_at"])
    assert abs((expires - created).total_seconds() - 300) < 5


def test_order_requires_login(anon):
    assert_error(anon.post("/api/orders", json={}), 401)
    assert_error(anon.get("/api/orders"), 401)


@pytest.mark.req("ORD-01")
def test_empty_cart_cannot_be_ordered(user1):
    assert_error(user1.post("/api/orders", json={}), 400, "CART_EMPTY")


@pytest.mark.req("STK-01")
def test_stock_reduced_after_cart_blocks_order(user1, admin):
    # 장바구니에 담은 뒤 재고가 줄어든 경우: 주문 시점에 다시 검사해야 한다
    fill_cart(user1, {"한정 수량 키보드": 3})
    admin.patch(f"/api/admin/products/{product_id('한정 수량 키보드')}/stock", json={"delta": -1, "memo": "파손"})

    body = assert_error(user1.post("/api/orders", json={}), 409, "OUT_OF_STOCK")
    assert body["detail"][0]["stock"] == 2 and body["detail"][0]["requested"] == 3
    assert stock_of("한정 수량 키보드") == 2              # 재고 변화 없음
    assert len(user1.get("/api/cart").json()["items"]) == 1  # 장바구니 유지
    assert user1.get("/api/orders").json() == []
    assert_integrity()


@pytest.mark.req("ORD-02")
def test_user_cancel_restores_stock_and_records_history(user1):
    before = stock_of("무선 이어폰")
    order_no = place_order(user1, {"무선 이어폰": 2})["order_no"]

    r = user1.post(f"/api/orders/{order_no}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert stock_of("무선 이어폰") == before
    assert [(h["from_status"], h["to_status"], h["reason"]) for h in r.json()["history"]] == [
        (None, "PENDING_PAYMENT", "ORDER_CREATED"),
        ("PENDING_PAYMENT", "CANCELLED", "USER_CANCELLED"),
    ]
    # 두 번 취소해도 재고가 두 번 늘지 않는다
    assert_error(user1.post(f"/api/orders/{order_no}/cancel"), 409, "INVALID_STATE_TRANSITION")
    assert stock_of("무선 이어폰") == before
    assert_integrity()


@pytest.mark.req("ORD-02")
@pytest.mark.parametrize("status", ["PAID", "PREPARING", "SHIPPED", "DELIVERED"])
def test_user_cannot_cancel_after_payment(user1, status):
    order_no = place_order(user1, {"무선 이어폰": 1})["order_no"]
    qa("POST", f"/orders/{order_no}/force-status", json={"status": status})
    assert_error(user1.post(f"/api/orders/{order_no}/cancel"), 409, "INVALID_STATE_TRANSITION")


@pytest.mark.req("ORD-03")
def test_expired_order_is_cancelled_by_job_and_stock_restored(user1):
    before = stock_of("무선 이어폰")
    expired = place_order(user1, {"무선 이어폰": 1})["order_no"]
    alive = place_order(user1, {"무선 이어폰": 1})["order_no"]
    qa("POST", f"/orders/{expired}/expire-now")

    assert qa("POST", "/jobs/expire-orders").json() == {"expired": [expired]}
    detail = user1.get(f"/api/orders/{expired}").json()
    assert detail["status"] == "CANCELLED"
    assert detail["history"][-1]["reason"] == "PAYMENT_EXPIRED"
    assert user1.get(f"/api/orders/{alive}").json()["status"] == "PENDING_PAYMENT"
    assert stock_of("무선 이어폰") == before - 1
    assert qa("POST", "/jobs/expire-orders").json() == {"expired": []}  # 두 번 돌려도 그대로
    assert_integrity()


@pytest.mark.req("ORD-03")
def test_payment_failed_order_also_expires(user1):
    order_no = place_order(user1, {"무선 이어폰": 1})["order_no"]
    qa("POST", f"/orders/{order_no}/transition", json={"status": "PAYMENT_FAILED"})
    qa("POST", f"/orders/{order_no}/expire-now")
    assert qa("POST", "/jobs/expire-orders").json() == {"expired": [order_no]}


@pytest.mark.req("ORD-04", "SEC-03")
@pytest.mark.security
def test_idor_other_users_order_is_not_found(user1, user2):
    order_no = place_order(user1, {"무선 이어폰": 1})["order_no"]
    assert_error(user2.get(f"/api/orders/{order_no}"), 404, "NOT_FOUND")
    assert_error(user2.post(f"/api/orders/{order_no}/cancel"), 404, "NOT_FOUND")
    assert user2.get("/api/orders").json() == []
    assert user1.get(f"/api/orders/{order_no}").json()["status"] == "PENDING_PAYMENT"


@pytest.mark.req("ORD-04")
def test_my_orders_newest_first(user1):
    first = place_order(user1, {"무선 이어폰": 1})["order_no"]
    second = place_order(user1, {"USB-C 충전기": 1})["order_no"]
    assert [o["order_no"] for o in user1.get("/api/orders").json()] == [second, first]


def test_tampered_token_cannot_order():
    assert_error(Client("x.y.z").post("/api/orders", json={}), 401)
