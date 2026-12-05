"""1단계 보안 기본 검증. 6단계에서 페이로드 세트를 확장한다."""
import pytest

from conftest import assert_error

SQLI = ["' OR '1'='1", "'; DROP TABLE products; --", "\" OR 1=1 --", "1' UNION SELECT email, password_hash FROM users --"]
XSS = ["<script>alert(1)</script>", "\"><img src=x onerror=alert(1)>"]


@pytest.mark.req("SEC-01")
@pytest.mark.security
@pytest.mark.parametrize("payload", SQLI)
def test_sqli_in_search_is_treated_as_text(anon, payload):
    r = anon.get("/api/products", params={"q": payload})
    assert r.status_code == 200
    assert r.json()["total"] == 0  # 조건이 참이 되어 전체가 나오면 취약
    assert anon.get("/api/products").json()["total"] == 29  # 테이블 멀쩡


@pytest.mark.req("SEC-01")
@pytest.mark.security
@pytest.mark.parametrize("payload", SQLI)
def test_sqli_in_login(anon, payload):
    assert_error(anon.post("/api/auth/login", json={"email": "user1@example.com", "password": payload}), 401)


@pytest.mark.req("SEC-01")
@pytest.mark.security
def test_sqli_in_category_filter(anon):
    r = anon.get("/api/products", params={"category": "가전' OR '1'='1"})
    assert r.status_code == 200 and r.json()["total"] == 0


@pytest.mark.req("SEC-02")
@pytest.mark.security
@pytest.mark.parametrize("payload", XSS)
def test_xss_payload_returned_only_as_json(anon, payload):
    r = anon.get("/api/products", params={"q": payload})
    assert r.headers["content-type"].startswith("application/json")
    assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.req("SEC-05")
@pytest.mark.security
def test_error_does_not_leak_internals(anon):
    r = anon.get("/api/products/not-a-number")
    body = assert_error(r, 422)
    text = r.text.lower()
    assert "traceback" not in text and "sqlalchemy" not in text and "psycopg" not in text
    assert body["code"] == "VALIDATION_ERROR"
