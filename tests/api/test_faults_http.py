"""HTTP 장애 주입 (QA-03, QA-06) + 장애 관리 API 자체 검증."""
import time

import pytest
import requests

from conftest import API, Client, assert_error, fault, qa

pytestmark = pytest.mark.usefixtures("fresh", "clean_faults")


@pytest.mark.req("QA-06")
def test_all_faults_disabled_by_default():
    items = qa("GET", "/faults").json()
    assert len(items) == 14  # 5단계 11종 + 6단계 취약 모드 3종
    assert not any(f["enabled"] for f in items)


@pytest.mark.req("QA-03")
@pytest.mark.parametrize("status, code", [(400, "BAD_REQUEST"), (401, "UNAUTHORIZED"), (403, "FORBIDDEN"),
                                          (404, "NOT_FOUND"), (500, "INTERNAL_ERROR")])
def test_http_error_injection(anon, status, code):
    fault("http.error", status=status, path_prefix="/api/products")
    r = anon.get("/api/products")
    body = assert_error(r, status, code)
    assert r.headers["x-fault-injected"] == "http.error"
    assert body["detail"] == {"fault": "http.error"}
    # 다른 경로·장애 관리 경로는 영향 없음
    assert anon.get("/api/health").status_code == 200
    assert qa("GET", "/faults").status_code == 200


@pytest.mark.req("QA-03")
def test_http_error_method_filter(user1):
    fault("http.error", status=500, path_prefix="/api/cart", method="POST")
    assert user1.get("/api/cart").status_code == 200
    assert_error(user1.post("/api/cart/items", json={"product_id": 1, "quantity": 1}), 500)


@pytest.mark.req("QA-03")
def test_probability_zero_never_fires(anon):
    fault("http.error", status=500, path_prefix="/api/products", probability=0.0)
    assert all(anon.get("/api/products").status_code == 200 for _ in range(10))


@pytest.mark.req("QA-03")
def test_latency_injection(anon):
    fault("http.latency", delay_ms=1000, path_prefix="/api/products")
    t = time.perf_counter()
    assert anon.get("/api/products").status_code == 200
    # 허용 오차 20%: Docker Desktop(WSL2) VM 시계가 호스트보다 ~7% 빠르게 흘러
    # 서버의 1초 sleep이 호스트에서 ~0.93초로 측정된다 (2026-12-05 실측, 컨테이너 내부 측정은 정확)
    assert time.perf_counter() - t >= 0.8
    t = time.perf_counter()
    anon.get("/api/health")
    assert time.perf_counter() - t < 0.5  # 다른 경로는 지연 없음


@pytest.mark.req("QA-03")
def test_timeout_injection_client_times_out():
    fault("http.timeout", timeout_ms=3000, path_prefix="/api/products")
    with pytest.raises(requests.Timeout):
        requests.get(f"{API}/api/products", timeout=1)
    # 서버가 다른 요청은 계속 처리한다 (async sleep이라 블로킹되지 않음)
    assert requests.get(f"{API}/api/health", timeout=1).status_code == 200


@pytest.mark.req("QA-03")
def test_timeout_returns_504_if_client_waits(anon):
    fault("http.timeout", timeout_ms=500, path_prefix="/api/products")
    r = anon.get("/api/products")
    assert_error(r, 504, "GATEWAY_TIMEOUT")
    assert r.headers["x-fault-injected"] == "http.timeout"


@pytest.mark.req("QA-06")
def test_reset_disables_everything(anon):
    fault("http.error", status=500, path_prefix="/api/products")
    fault("payment.decline")
    qa("POST", "/faults/reset")
    assert anon.get("/api/products").status_code == 200
    assert not any(f["enabled"] for f in qa("GET", "/faults").json())


@pytest.mark.req("QA-06")
def test_data_reset_also_clears_faults(anon):
    fault("http.error", status=500, path_prefix="/api/products")
    qa("POST", "/reset")
    assert anon.get("/api/products").status_code == 200


@pytest.mark.req("QA-06")
def test_disable_single_fault(anon):
    fault("http.error", status=500, path_prefix="/api/products")
    fault("http.error", enabled=False)
    assert anon.get("/api/products").status_code == 200


@pytest.mark.req("QA-06")
@pytest.mark.parametrize("key, params, code", [
    ("http.error", {"status": 418}, "INVALID_FAULT_PARAMS"),
    ("http.error", {"path_prefix": "/api/qa"}, "INVALID_FAULT_PARAMS"),        # 장애 관리 경로를 막으면 복구 불가
    ("http.error", {"path_prefix": "/api"}, "INVALID_FAULT_PARAMS"),           # /api 전체 = 관리 경로 포함
    ("http.error", {"path_prefix": "/api/admin"}, "INVALID_FAULT_PARAMS"),     # /api/admin/faults 포함
    ("http.latency", {"delay_ms": 999999}, "INVALID_FAULT_PARAMS"),
    ("http.error", {"probability": 2}, "INVALID_FAULT_PARAMS"),
    ("http.error", {"status": "500"}, "INVALID_FAULT_PARAMS"),                 # 타입
    ("http.error", {"unknown": 1}, "INVALID_FAULT_PARAMS"),
])
def test_invalid_fault_params_rejected(key, params, code):
    r = qa("PUT", f"/faults/{key}", json={"enabled": True, "params": params})
    assert_error(r, 422, code)


def test_unknown_fault_key():
    assert_error(qa("PUT", "/faults/no.such", json={"enabled": True}), 404)


@pytest.mark.req("AUTH-05", "SEC-06")
@pytest.mark.security
def test_fault_admin_requires_admin(user1, admin, anon):
    assert_error(user1.get("/api/admin/faults"), 403)
    assert_error(anon.get("/api/admin/faults"), 401)
    assert_error(Client().put("/api/qa/faults/http.error", json={"enabled": True}), 403)  # QA 토큰 없음
    r = admin.put("/api/admin/faults/http.error", json={"enabled": True, "params": {"status": 503 - 3}})
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert admin.post("/api/admin/faults/reset").status_code == 200
