import pytest

from conftest import assert_error


def names(r):
    return [p["name"] for p in r.json()["items"]]


@pytest.mark.req("PROD-01")
def test_default_paging(anon):
    body = anon.get("/api/products").json()
    assert body["page"] == 1 and body["size"] == 20
    assert body["total"] == 29  # 시드 30개 중 판매중지 1개 제외
    assert len(body["items"]) == 20


@pytest.mark.req("PROD-01")
def test_last_page_and_beyond(anon):
    assert len(anon.get("/api/products", params={"page": 2}).json()["items"]) == 9
    assert anon.get("/api/products", params={"page": 99}).json()["items"] == []


@pytest.mark.req("PROD-01")
@pytest.mark.parametrize("params", [{"page": 0}, {"size": 0}, {"size": 101}, {"page": "abc"}])
def test_invalid_paging_rejected(anon, params):
    assert_error(anon.get("/api/products", params=params), 422, "VALIDATION_ERROR")


@pytest.mark.req("PROD-02")
def test_search_partial_and_case_insensitive(anon):
    assert names(anon.get("/api/products", params={"q": "이어폰"})) == ["무선 이어폰"]
    assert names(anon.get("/api/products", params={"q": "usb-c"})) == ["USB-C 충전기"]


@pytest.mark.req("PROD-02")
def test_search_percent_is_literal(anon):
    # '%'가 와일드카드로 해석되면 전체 상품이 나온다
    assert names(anon.get("/api/products", params={"q": "100%"})) == ["100% 오렌지 주스"]
    assert anon.get("/api/products", params={"q": "_"}).json()["total"] == 0


@pytest.mark.req("PROD-02")
def test_search_no_result(anon):
    assert anon.get("/api/products", params={"q": "존재하지않는상품"}).json()["total"] == 0


@pytest.mark.req("PROD-03")
def test_filter_category_and_price_range(anon):
    r = anon.get("/api/products", params={"category": "가전", "min_price": 50000, "max_price": 130000, "size": 100})
    items = r.json()["items"]
    assert items and all(p["category"] == "가전" and 50000 <= p["price"] <= 130000 for p in items)
    assert sorted(names(r)) == sorted(["무선 이어폰", "블루투스 스피커", "한정 수량 키보드"])


@pytest.mark.req("PROD-03")
def test_price_boundary_is_inclusive(anon):
    r = anon.get("/api/products", params={"min_price": 89000, "max_price": 89000})
    assert names(r) == ["무선 이어폰"]


@pytest.mark.req("PROD-03")
def test_min_greater_than_max_rejected(anon):
    assert_error(anon.get("/api/products", params={"min_price": 2, "max_price": 1}), 422)


@pytest.mark.req("PROD-03")
def test_in_stock_filter_excludes_sold_out(anon):
    all_names = names(anon.get("/api/products", params={"size": 100}))
    in_stock = names(anon.get("/api/products", params={"size": 100, "in_stock": "true"}))
    assert "품절 테스트 상품" in all_names
    assert "품절 테스트 상품" not in in_stock
    assert len(in_stock) == len(all_names) - 1


@pytest.mark.req("PROD-04")
@pytest.mark.parametrize(
    "sort, key, reverse",
    [("price_asc", "price", False), ("price_desc", "price", True), ("name", "name", False)],
)
def test_sort_order(anon, sort, key, reverse):
    items = anon.get("/api/products", params={"sort": sort, "size": 100}).json()["items"]
    values = [p[key] for p in items]
    assert values == sorted(values, reverse=reverse)


@pytest.mark.req("PROD-04")
def test_sort_newest_is_default(anon):
    first = anon.get("/api/products").json()["items"][0]["name"]
    assert first == "품절 테스트 상품"  # 시드에서 가장 늦게 등록된 활성 상품


@pytest.mark.req("PROD-04", "SEC-01")
@pytest.mark.security
@pytest.mark.parametrize("sort", ["price", "id; DROP TABLE products", "created_at desc", ""])
def test_sort_rejects_unknown_value(anon, sort):
    assert_error(anon.get("/api/products", params={"sort": sort}), 422, "VALIDATION_ERROR")


@pytest.mark.req("PROD-05")
def test_inactive_product_hidden(anon):
    assert "판매중지 테스트 상품" not in names(anon.get("/api/products", params={"size": 100}))
    assert anon.get("/api/products", params={"q": "판매중지"}).json()["total"] == 0


@pytest.mark.req("PROD-05")
def test_product_detail_and_404(anon):
    pid = anon.get("/api/products", params={"q": "무선 이어폰"}).json()["items"][0]["id"]
    assert anon.get(f"/api/products/{pid}").json()["name"] == "무선 이어폰"
    assert_error(anon.get("/api/products/999999"), 404, "NOT_FOUND")


def test_categories(anon):
    assert anon.get("/api/products/categories").json() == ["가전", "도서", "생활", "식품", "패션"]
