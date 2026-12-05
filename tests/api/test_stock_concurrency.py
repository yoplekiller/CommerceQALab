"""재고 동시성 (STK-01): 동시에 주문이 몰려도 초과 판매 0, 원장과 재고 일치."""
import concurrent.futures as cf

import pytest

from conftest import (assert_error, assert_integrity, fill_cart, new_customer, place_order, product_id, qa,
                      stock_of)

pytestmark = pytest.mark.usefixtures("fresh")
KEYBOARD = "한정 수량 키보드"  # 재고 3


def run_parallel(fn, items):
    with cf.ThreadPoolExecutor(max_workers=len(items)) as pool:
        return list(pool.map(fn, items))


@pytest.mark.req("STK-01")
def test_no_overselling_under_concurrent_orders():
    clients = [new_customer() for _ in range(10)]
    for c in clients:
        fill_cart(c, {KEYBOARD: 1})  # 담을 때는 재고 3 ≥ 1 이라 모두 성공

    results = run_parallel(lambda c: c.post("/api/orders", json={}), clients)

    codes = sorted(r.status_code for r in results)
    assert codes == [201] * 3 + [409] * 7, [r.text for r in results]
    assert all(r.json()["code"] == "OUT_OF_STOCK" for r in results if r.status_code == 409)
    assert stock_of(KEYBOARD) == 0
    assert_integrity()


@pytest.mark.req("STK-01", "ORD-01")
def test_double_submit_creates_single_order(user1):
    fill_cart(user1, {"무선 이어폰": 1})
    results = run_parallel(lambda _: user1.post("/api/orders", json={}), range(5))

    codes = sorted(r.status_code for r in results)
    assert codes == [201] + [400] * 4, [r.text for r in results]
    assert len(user1.get("/api/orders").json()) == 1
    assert_integrity()


@pytest.mark.req("STK-01", "ORD-03")
def test_cancel_and_expiry_race_releases_stock_once(user1):
    before = stock_of("무선 이어폰")
    order_no = place_order(user1, {"무선 이어폰": 2})["order_no"]
    qa("POST", f"/orders/{order_no}/expire-now")

    jobs = [lambda: user1.post(f"/api/orders/{order_no}/cancel"), lambda: qa("POST", "/jobs/expire-orders")] * 3
    run_parallel(lambda f: f(), jobs)

    assert user1.get(f"/api/orders/{order_no}").json()["status"] == "CANCELLED"
    assert stock_of("무선 이어폰") == before  # 두 번 복구되면 before + 2
    assert_integrity()


@pytest.mark.req("STK-02")
def test_admin_stock_adjust_and_ledger(admin):
    pid = product_id(KEYBOARD)
    r = admin.patch(f"/api/admin/products/{pid}/stock", json={"delta": 5, "memo": "입고"})
    assert r.status_code == 200 and r.json()["stock"] == 8
    assert qa("GET", f"/stock-movements/{pid}").json()[-1] == {"delta": 5, "reason": "ADJUST", "order_id": None, "memo": "입고"}
    assert_integrity()


@pytest.mark.req("STK-01")
def test_stock_cannot_go_negative(admin):
    pid = product_id(KEYBOARD)
    body = assert_error(admin.patch(f"/api/admin/products/{pid}/stock", json={"delta": -4, "memo": "x"}), 409, "NEGATIVE_STOCK")
    assert body["detail"] == {"stock": 3, "delta": -4}
    assert admin.patch(f"/api/admin/products/{pid}/stock", json={"delta": -3, "memo": "x"}).json()["stock"] == 0  # 경계
    assert_error(admin.patch(f"/api/admin/products/{pid}/stock", json={"delta": 0, "memo": "x"}), 422)


@pytest.mark.req("AUTH-05")
def test_customer_cannot_adjust_stock(user1):
    assert_error(user1.patch(f"/api/admin/products/{product_id(KEYBOARD)}/stock", json={"delta": 1, "memo": "x"}), 403)
