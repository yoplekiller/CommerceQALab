import concurrent.futures as cf

import pytest

from conftest import assert_error, fill_cart, new_customer, place_order, qa

pytestmark = pytest.mark.usefixtures("fresh")


def quote(client, code):
    return client.post("/api/coupons/validate", json={"code": code})


@pytest.mark.req("CPN-01")
def test_fixed_coupon_discount(user1):
    fill_cart(user1, {"무선 이어폰": 1})  # 89,000
    r = quote(user1, "WELCOME5000")
    assert r.status_code == 200
    assert r.json() == {"code": "WELCOME5000", "name": "신규가입 5천원",
                        "items_amount": 89000, "discount_amount": 5000, "total_amount": 84000}


@pytest.mark.req("CPN-01")
def test_coupon_code_is_case_insensitive(user1):
    fill_cart(user1, {"무선 이어폰": 1})
    assert quote(user1, " welcome5000 ").json()["discount_amount"] == 5000


@pytest.mark.req("CPN-01")
@pytest.mark.parametrize("items, expected", [
    ({"무선 이어폰": 1}, 8900),            # 10% = 8,900
    ({"노이즈캔슬링 헤드폰": 1}, 20000),    # 10% = 32,900 → 상한 20,000
])
def test_percent_coupon_with_cap(user1, items, expected):
    fill_cart(user1, items)
    assert quote(user1, "PCT10").json()["discount_amount"] == expected


@pytest.mark.req("CPN-02")
@pytest.mark.parametrize("items, ok", [
    ({"오버핏 후드티": 1}, False),   # 49,000: 최소 50,000 미달
    ({"USB-C 충전기": 2}, True),     # 50,000: 경계값 (이상이면 사용 가능)
])
def test_min_order_amount_boundary(user1, items, ok):
    fill_cart(user1, items)
    r = quote(user1, "WELCOME5000")
    if ok:
        assert r.status_code == 200 and r.json()["total_amount"] == 45000
    else:
        body = assert_error(r, 400, "COUPON_MIN_ORDER_NOT_MET")
        assert body["detail"] == {"min_order_amount": 50000, "items_amount": 49000}


@pytest.mark.req("CPN-02")
def test_expired_and_unknown_coupon(user1):
    fill_cart(user1, {"무선 이어폰": 1})
    assert_error(quote(user1, "EXPIRED1000"), 400, "COUPON_EXPIRED")
    assert_error(quote(user1, "NO_SUCH_COUPON"), 404, "COUPON_NOT_FOUND")


@pytest.mark.req("CPN-03")
def test_only_one_coupon_per_order(user1):
    fill_cart(user1, {"무선 이어폰": 1})
    r = user1.post("/api/orders", json={"coupon_code": ["PCT10", "WELCOME5000"]})
    assert_error(r, 422, "VALIDATION_ERROR")
    assert user1.get("/api/orders").json() == []  # 주문이 만들어지지 않았다


@pytest.mark.req("CPN-04", "ORD-01")
def test_order_applies_coupon_and_it_cannot_be_reused(user1):
    order = place_order(user1, {"무선 이어폰": 1}, "PCT10")
    assert (order["items_amount"], order["discount_amount"], order["total_amount"]) == (89000, 8900, 80100)
    assert order["coupon_code"] == "PCT10"

    fill_cart(user1, {"무선 이어폰": 1})
    assert_error(quote(user1, "PCT10"), 409, "COUPON_ALREADY_USED")
    assert_error(user1.post("/api/orders", json={"coupon_code": "PCT10"}), 409, "COUPON_ALREADY_USED")


@pytest.mark.req("CPN-05")
@pytest.mark.parametrize("how", ["user_cancel", "payment_expired"])
def test_coupon_restored_when_cancelled_before_payment(user1, how):
    order = place_order(user1, {"무선 이어폰": 1}, "PCT10")
    if how == "user_cancel":
        assert user1.post(f"/api/orders/{order['order_no']}/cancel").status_code == 200
    else:
        qa("POST", f"/orders/{order['order_no']}/expire-now")
        assert qa("POST", "/jobs/expire-orders").json()["expired"] == [order["order_no"]]
    fill_cart(user1, {"무선 이어폰": 1})
    assert quote(user1, "PCT10").status_code == 200


@pytest.mark.req("CPN-05")
def test_coupon_not_restored_when_cancelled_after_payment(user1):
    order = place_order(user1, {"무선 이어폰": 1}, "PCT10")
    qa("POST", f"/orders/{order['order_no']}/transition", json={"status": "PAID"})
    assert qa("POST", f"/orders/{order['order_no']}/transition", json={"status": "CANCELLED"}).status_code == 200
    fill_cart(user1, {"무선 이어폰": 1})
    assert_error(quote(user1, "PCT10"), 409, "COUPON_ALREADY_USED")


@pytest.mark.req("CPN-04")
def test_limited_coupon_exhausted(user1, user2):
    place_order(user1, {"무선 이어폰": 1}, "LIMITED1")
    fill_cart(user2, {"무선 이어폰": 1})
    assert_error(quote(user2, "LIMITED1"), 409, "COUPON_EXHAUSTED")


@pytest.mark.req("CPN-04")
def test_limited_coupon_concurrent_use_only_one_wins():
    clients = [new_customer() for _ in range(6)]
    for c in clients:
        fill_cart(c, {"무선 이어폰": 1})
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda c: c.post("/api/orders", json={"coupon_code": "LIMITED1"}), clients))
    codes = sorted(r.status_code for r in results)
    assert codes == [201] + [409] * 5, [r.text for r in results]
    assert all(r.json()["code"] == "COUPON_EXHAUSTED" for r in results if r.status_code == 409)
