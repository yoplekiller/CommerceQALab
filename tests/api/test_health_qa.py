import pytest
import requests

from conftest import API, QA_TOKEN


def test_health_ok(anon):
    r = anon.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok" and r.json()["db"] == "ok"


def test_swagger_available(anon):
    assert anon.get("/api/docs").status_code == 200
    spec = anon.get("/api/openapi.json").json()
    assert "/api/cart/items" in spec["paths"]


@pytest.mark.req("QA-02")
@pytest.mark.parametrize("headers", [{}, {"X-QA-Token": "wrong"}])
def test_qa_api_requires_token(headers):
    r = requests.post(f"{API}/api/qa/reset", headers=headers, timeout=10)
    assert r.status_code == 403
    assert r.json()["code"] == "FORBIDDEN"


@pytest.mark.req("QA-01")
def test_qa_reset_restores_seed(new_email, anon):
    # 데이터를 바꾼 뒤 초기화하면 시드 상태로 돌아와야 한다
    anon.post("/api/auth/register", json={"email": new_email, "password": "Abcd1234"})
    h = {"X-QA-Token": QA_TOKEN}
    r = requests.post(f"{API}/api/qa/reset", headers=h, timeout=30)
    assert r.json() == {"users": 3, "products": 30, "coupons": 4}
    counts = requests.get(f"{API}/api/qa/status", headers=h, timeout=10).json()["counts"]
    assert counts == {"users": 3, "products": 30, "cart_items": 0, "coupons": 4, "orders": 0}
    login = anon.post("/api/auth/login", json={"email": new_email, "password": "Abcd1234"})
    assert login.status_code == 401


@pytest.mark.req("QA-01")
def test_concurrent_resets_are_serialized():
    # 회귀: 병렬 워커가 동시에 reset을 부르면 DROP TABLE 충돌로 500이 났다 (2026-12-05)
    from concurrent.futures import ThreadPoolExecutor

    def call(_):
        return requests.post(f"{API}/api/qa/reset", headers={"X-QA-Token": QA_TOKEN}, timeout=60).status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        codes = list(pool.map(call, range(5)))
    assert codes == [200] * 5
    counts = requests.get(f"{API}/api/qa/status", headers={"X-QA-Token": QA_TOKEN}, timeout=10).json()["counts"]
    assert counts["products"] == 30 and counts["users"] == 3
