"""SEC-01·02·05: 페이로드 세트를 사용자 입력이 닿는 모든 곳에 넣는다.
기대: 500이 나지 않고, DB 오류가 새지 않고, 조건이 참이 되거나(데이터 노출) 지연(시간 기반)되지 않는다."""
import time
import uuid

import pytest

from conftest import checkout, confirm, place_order
from payloads import LEAK_MARKERS, SQLI, TIME_BASED_LIMIT_SECONDS, XSS

pytestmark = [pytest.mark.security]


def assert_safe(r, allowed: set[int], elapsed: float | None = None):
    assert r.status_code in allowed, (r.status_code, r.text[:300])
    text = r.text.lower()
    assert not any(m in text for m in LEAK_MARKERS), r.text[:300]
    assert r.headers["content-type"].startswith("application/json")
    if elapsed is not None:
        assert elapsed < TIME_BASED_LIMIT_SECONDS, f"시간 기반 SQLi 의심: {elapsed:.2f}s"


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from _strings(v)


def timed(fn):
    t = time.perf_counter()
    r = fn()
    return r, time.perf_counter() - t


@pytest.mark.req("SEC-01")
@pytest.mark.parametrize("payload", SQLI)
def test_sqli_search_no_match_no_delay(anon, payload):
    r, sec = timed(lambda: anon.get("/api/products", params={"q": payload}))
    assert_safe(r, {200}, sec)
    assert r.json()["total"] == 0


@pytest.mark.req("SEC-01")
@pytest.mark.parametrize("payload", SQLI)
def test_sqli_category_and_sort(anon, payload):
    r, sec = timed(lambda: anon.get("/api/products", params={"category": payload[:50]}))
    assert_safe(r, {200}, sec)
    assert r.json()["total"] == 0
    assert_safe(anon.get("/api/products", params={"sort": payload}), {422})  # 화이트리스트 밖


@pytest.mark.req("SEC-01")
@pytest.mark.parametrize("payload", SQLI)
def test_sqli_coupon_code(user2, payload):
    r, sec = timed(lambda: user2.post("/api/coupons/validate", json={"code": payload}))
    assert_safe(r, {404, 422}, sec)  # 40자 넘으면 422, 아니면 '사용할 수 없는 쿠폰'


@pytest.mark.req("SEC-01", "SEC-03")
@pytest.mark.parametrize("payload", SQLI)
def test_sqli_path_params(user2, payload):
    for path in (f"/api/orders/{payload}", f"/api/payments/{payload}/cancel"):
        method = user2.get if path.startswith("/api/orders") else user2.post
        kw = {} if method == user2.get else {"json": {"reason": "x"}}
        r, sec = timed(lambda: method(path, **kw))
        assert_safe(r, {404, 405, 422}, sec)


@pytest.mark.req("SEC-01")
@pytest.mark.parametrize("payload", SQLI)
def test_sqli_register_password_is_just_text(anon, payload):
    """비밀번호에 넣은 페이로드도 그냥 문자열로 해시된다 (규칙에 맞추려 Aa1 덧붙임)."""
    email = f"inj-{uuid.uuid4().hex[:8]}@example.com"
    pw = (payload + "Aa1")[:64]
    if len(pw) < 8:
        pw = pw.ljust(8, "x")
    r = anon.post("/api/auth/register", json={"email": email, "password": pw})
    assert_safe(r, {201, 422})
    if r.status_code == 201:
        assert anon.post("/api/auth/login", json={"email": email, "password": pw}).status_code == 200


@pytest.mark.req("SEC-02")
@pytest.mark.parametrize("payload", XSS)
def test_xss_reflected_inputs_are_json_only(anon, user2, payload):
    for r in (anon.get("/api/products", params={"q": payload}),
              user2.post("/api/coupons/validate", json={"code": payload[:40]})):
        assert_safe(r, {200, 404, 422})
        assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.req("SEC-02")
@pytest.mark.parametrize("payload", XSS)
def test_xss_stored_in_cancel_reason_returned_verbatim_as_data(user2, payload):
    """저장형: 환불 사유에 넣은 스크립트는 변형 없이 '데이터'로만 돌아온다.
    API가 HTML 인코딩하지 않는 것은 의도 — 출력 시 이스케이프는 화면(React) 책임이고 E2E에서 확인한다."""
    order = place_order(user2, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    assert confirm(user2, pk, order["order_no"], order["total_amount"]).status_code == 200
    r = user2.post(f"/api/payments/{pk}/cancel", json={"reason": payload})
    assert_safe(r, {200})
    detail = user2.get(f"/api/orders/{order['order_no']}")
    assert detail.headers["content-type"].startswith("application/json")
    assert payload in set(_strings(detail.json()))  # 이스케이프·삭제 없이 그대로 저장
