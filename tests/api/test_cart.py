import pytest

from conftest import assert_error, product_id

EARPHONE = "무선 이어폰"          # 89,000원, 재고 50
KEYBOARD = "한정 수량 키보드"      # 재고 3
SOLD_OUT = "품절 테스트 상품"      # 재고 0


@pytest.mark.req("CART-01")
def test_cart_requires_login(anon):
    assert_error(anon.get("/api/cart"), 401)
    assert_error(anon.post("/api/cart/items", json={"product_id": 1, "quantity": 1}), 401)


@pytest.mark.req("CART-02", "CART-04")
def test_add_same_product_merges_quantity_and_server_calculates_total(user1):
    pid = product_id(EARPHONE)
    user1.post("/api/cart/items", json={"product_id": pid, "quantity": 1})
    r = user1.post("/api/cart/items", json={"product_id": pid, "quantity": 2})
    assert r.status_code == 201
    cart = r.json()
    assert len(cart["items"]) == 1
    assert cart["items"][0]["quantity"] == 3
    assert cart["items"][0]["subtotal"] == 89000 * 3
    assert cart["total_amount"] == 89000 * 3 and cart["total_quantity"] == 3


@pytest.mark.req("CART-04", "SEC-04")
@pytest.mark.security
def test_client_price_is_ignored(user1):
    pid = product_id(EARPHONE)
    r = user1.post("/api/cart/items", json={"product_id": pid, "quantity": 1, "price": 1, "unit_price": 1})
    assert r.json()["total_amount"] == 89000


@pytest.mark.req("CART-02")
@pytest.mark.parametrize("qty", [0, -1, 100])
def test_add_quantity_out_of_range(user1, qty):
    r = user1.post("/api/cart/items", json={"product_id": product_id(EARPHONE), "quantity": qty})
    assert_error(r, 422, "VALIDATION_ERROR")


@pytest.mark.req("CART-02")
def test_merged_quantity_over_limit(user1):
    # 재고가 99 이상인 상품으로 합산 한도(99)만 검증
    pid = product_id("USB-C 충전기")  # 재고 100
    user1.post("/api/cart/items", json={"product_id": pid, "quantity": 99})
    assert_error(user1.post("/api/cart/items", json={"product_id": pid, "quantity": 1}), 400, "QUANTITY_LIMIT")


@pytest.mark.req("CART-03")
def test_stock_boundary(user1):
    pid = product_id(KEYBOARD)
    assert user1.post("/api/cart/items", json={"product_id": pid, "quantity": 3}).status_code == 201
    body = assert_error(user1.post("/api/cart/items", json={"product_id": pid, "quantity": 1}), 409, "OUT_OF_STOCK")
    assert body["detail"] == {"product_id": pid, "stock": 3, "requested": 4}


@pytest.mark.req("CART-03")
def test_sold_out_product_cannot_be_added(user1):
    assert_error(user1.post("/api/cart/items", json={"product_id": product_id(SOLD_OUT), "quantity": 1}), 409, "OUT_OF_STOCK")


@pytest.mark.req("PROD-05")
def test_unknown_product_cannot_be_added(user1):
    assert_error(user1.post("/api/cart/items", json={"product_id": 999999, "quantity": 1}), 404)


@pytest.mark.req("CART-03")
def test_update_quantity_and_stock_check(user1):
    pid = product_id(KEYBOARD)
    item_id = user1.post("/api/cart/items", json={"product_id": pid, "quantity": 1}).json()["items"][0]["id"]
    assert user1.patch(f"/api/cart/items/{item_id}", json={"quantity": 3}).json()["total_quantity"] == 3
    assert_error(user1.patch(f"/api/cart/items/{item_id}", json={"quantity": 4}), 409, "OUT_OF_STOCK")


def test_remove_and_clear(user1):
    a = user1.post("/api/cart/items", json={"product_id": product_id(EARPHONE), "quantity": 1}).json()
    user1.post("/api/cart/items", json={"product_id": product_id(KEYBOARD), "quantity": 1})
    r = user1.delete(f"/api/cart/items/{a['items'][0]['id']}")
    assert [i["name"] for i in r.json()["items"]] == [KEYBOARD]
    assert user1.delete("/api/cart").json() == {"items": [], "total_quantity": 0, "total_amount": 0}


@pytest.mark.req("CART-01", "SEC-03")
@pytest.mark.security
def test_idor_other_users_cart_item_is_not_found(user1, user2):
    item_id = user1.post("/api/cart/items", json={"product_id": product_id(EARPHONE), "quantity": 1}).json()["items"][0]["id"]

    # user2가 user1의 항목 ID로 수정·삭제 시도 → 존재하지 않는 것처럼 404
    assert_error(user2.patch(f"/api/cart/items/{item_id}", json={"quantity": 5}), 404, "NOT_FOUND")
    assert_error(user2.delete(f"/api/cart/items/{item_id}"), 404, "NOT_FOUND")
    # 응답이 "아예 없는 ID"와 구분되지 않아야 한다
    missing = user2.delete("/api/cart/items/999999").json()
    assert user2.delete(f"/api/cart/items/{item_id}").json() == missing

    # user1의 항목은 그대로
    cart = user1.get("/api/cart").json()
    assert cart["items"][0]["quantity"] == 1
    assert user2.get("/api/cart").json()["items"] == []
