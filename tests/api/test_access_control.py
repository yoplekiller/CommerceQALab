"""SEC-03·AUTH-04·05: 접근제어.
1) OpenAPI의 모든 엔드포인트를 자동으로 훑어 인증 없이/고객 권한으로 막히는지 확인한다.
   → 나중에 인증을 빼먹은 API가 추가되면 이 테스트가 잡는다 (공개 목록에 없으면 실패).
2) 수평 권한(IDOR): 다른 고객의 주문·결제·장바구니를 조회·변경할 수 없다."""
import re

import pytest
import requests

from conftest import API, Client, checkout, confirm, new_customer, place_order, product_id

pytestmark = [pytest.mark.security]

# 인증 없이 열려 있어야 하는 것만 명시. 여기 없는 엔드포인트는 전부 인증 필요로 간주한다.
PUBLIC = {
    ("GET", "/api/health"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"),
    ("GET", "/api/products"),
    ("GET", "/api/products/categories"),
    ("GET", "/api/products/{product_id}"),
    ("POST", "/api/mock-pg/checkout"),  # PG 결제창 흉내 (실제 PG도 인증 없이 결제창을 띄움)
    ("POST", "/api/webhooks/mock-pg"),  # 서명으로 보호 (test_faults_domain의 위조 웹훅 테스트)
    ("POST", "/api/webhooks/toss"),  # 토스 서버가 호출 — 서명(오면 검증) + 본문 불신·토스 재조회 (test_toss_sandbox)
}


def _operations():
    spec = requests.get(f"{API}/api/openapi.json", timeout=10).json()
    for path, ops in spec["paths"].items():
        for method in ops:
            yield method.upper(), path


OPS = sorted(set(_operations()))
PROTECTED = [op for op in OPS if op not in PUBLIC]


def _call(client: Client, method: str, path: str, headers: dict | None = None):
    url = re.sub(r"\{[^}]+\}", "1", path)
    return getattr(client, method.lower())(url, json={}, headers=headers or {})


def test_openapi_lists_endpoints():
    assert len(OPS) > 30 and set(PUBLIC) <= set(OPS), "공개 목록이 실제 API와 어긋남"


@pytest.mark.req("AUTH-04", "QA-02")
@pytest.mark.parametrize("method,path", PROTECTED, ids=[f"{m} {p}" for m, p in PROTECTED])
def test_every_protected_endpoint_rejects_anonymous(anon, method, path):
    r = _call(anon, method, path)
    expected = 403 if path.startswith("/api/qa") else 401  # QA는 토큰 헤더 방식 → 403
    assert r.status_code == expected, (r.status_code, r.text[:200])


ADMIN_OPS = [op for op in PROTECTED if op[1].startswith("/api/admin")]


@pytest.mark.req("AUTH-05")
@pytest.mark.parametrize("method,path", ADMIN_OPS, ids=[f"{m} {p}" for m, p in ADMIN_OPS])
def test_every_admin_endpoint_forbidden_for_customer(user2, method, path):
    assert _call(user2, method, path).status_code == 403


QA_OPS = [op for op in PROTECTED if op[1].startswith("/api/qa")]


@pytest.mark.req("QA-02")
@pytest.mark.parametrize("method,path", QA_OPS, ids=[f"{m} {p}" for m, p in QA_OPS])
def test_qa_endpoints_reject_customer_and_admin_jwt(user2, admin, method, path):
    """QA API는 JWT(관리자 포함)로 열리지 않는다 — QA 토큰만."""
    assert _call(user2, method, path).status_code == 403
    assert _call(admin, method, path, headers={"X-QA-Token": "wrong"}).status_code == 403


# ───────────── 수평 권한 (IDOR) ─────────────

@pytest.fixture
def victim_and_attacker():
    victim, attacker = new_customer(), new_customer()
    pending = place_order(victim, {"무선 이어폰": 1})
    paid = place_order(victim, {"무선 이어폰": 1})
    pk = checkout(paid["order_no"], paid["total_amount"])
    assert confirm(victim, pk, paid["order_no"], paid["total_amount"]).status_code == 200
    r = victim.post("/api/cart/items", json={"product_id": product_id("무선 이어폰"), "quantity": 1})
    assert r.status_code == 201
    item_id = r.json()["items"][0]["id"]
    return victim, attacker, pending, paid, pk, item_id


@pytest.mark.req("SEC-03")
def test_idor_orders_payments_cart(victim_and_attacker):
    victim, attacker, pending, paid, pk, item_id = victim_and_attacker

    # 주문: 조회·취소·목록
    for o in (pending, paid):
        assert attacker.get(f"/api/orders/{o['order_no']}").status_code == 404
    assert attacker.post(f"/api/orders/{pending['order_no']}/cancel").status_code == 404
    assert pending["order_no"] not in [o["order_no"] for o in attacker.get("/api/orders").json()]

    # 결제: 남의 주문을 내가 승인 / 남의 결제를 환불
    pk2 = checkout(pending["order_no"], pending["total_amount"])
    assert confirm(attacker, pk2, pending["order_no"], pending["total_amount"]).status_code == 404
    assert attacker.post(f"/api/payments/{pk}/cancel", json={"reason": "남의 결제"}).status_code == 404

    # 장바구니: 남의 항목 수정·삭제
    assert attacker.patch(f"/api/cart/items/{item_id}", json={"quantity": 5}).status_code == 404
    assert attacker.delete(f"/api/cart/items/{item_id}").status_code == 404

    # 피해자 데이터는 그대로
    assert victim.get(f"/api/orders/{pending['order_no']}").json()["status"] == "PENDING_PAYMENT"
    assert victim.get(f"/api/orders/{paid['order_no']}").json()["status"] == "PAID"
    assert victim.get("/api/cart").json()["items"][0]["quantity"] == 1


@pytest.mark.req("SEC-03")
def test_idor_response_same_as_nonexistent(victim_and_attacker):
    """남의 주문과 없는 주문의 응답이 같아야 주문번호 존재 여부를 알 수 없다."""
    _, attacker, pending, *_ = victim_and_attacker
    a = attacker.get(f"/api/orders/{pending['order_no']}")
    b = attacker.get("/api/orders/ORD-DOES-NOT-EXIST")
    assert (a.status_code, a.json()) == (b.status_code, b.json())
