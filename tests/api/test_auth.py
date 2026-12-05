import base64
import os
import json

import pytest

from conftest import ADMIN, USER1, Client, assert_error, login


@pytest.mark.req("AUTH-01")
def test_register_then_login(anon, new_email):
    r = anon.post("/api/auth/register", json={"email": new_email, "password": "Abcd1234"})
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == new_email and body["role"] == "customer"
    assert "password" not in json.dumps(body)  # SEC-05: 해시 비노출

    r = anon.post("/api/auth/login", json={"email": new_email, "password": "Abcd1234"})
    assert r.status_code == 200
    assert r.json()["token_type"] == "bearer" and r.json()["expires_in"] == 3600


@pytest.mark.req("AUTH-01")
def test_register_duplicate_email_case_insensitive(anon, new_email):
    anon.post("/api/auth/register", json={"email": new_email, "password": "Abcd1234"})
    r = anon.post("/api/auth/register", json={"email": new_email.upper(), "password": "Abcd1234"})
    assert_error(r, 409, "EMAIL_TAKEN")


@pytest.mark.req("AUTH-02")
@pytest.mark.parametrize(
    "password, ok",
    [
        ("Abcd123", False),        # 7자: 경계 아래
        ("Abcd1234", True),        # 8자: 경계
        ("A1" + "a" * 62, True),   # 64자: 경계
        ("A1" + "a" * 63, False),  # 65자: 경계 위
        ("abcdefgh", False),       # 숫자 없음
        ("12345678", False),       # 영문 없음
    ],
)
def test_password_rule_boundaries(anon, new_email, password, ok):
    r = anon.post("/api/auth/register", json={"email": new_email, "password": password})
    if ok:
        assert r.status_code == 201, r.text
    else:
        assert_error(r, 422, "VALIDATION_ERROR")


@pytest.mark.req("AUTH-01")
@pytest.mark.parametrize("email", ["not-an-email", "", "a@", "@example.com"])
def test_register_invalid_email(anon, email):
    assert_error(anon.post("/api/auth/register", json={"email": email, "password": "Abcd1234"}), 422)


@pytest.mark.req("AUTH-03")
def test_login_failure_does_not_reveal_account_existence(anon):
    wrong_pw = anon.post("/api/auth/login", json={"email": USER1[0], "password": "Wrong1234"})
    no_user = anon.post("/api/auth/login", json={"email": "nobody@example.com", "password": "Wrong1234"})
    assert_error(wrong_pw, 401, "UNAUTHORIZED")
    assert_error(no_user, 401, "UNAUTHORIZED")
    assert wrong_pw.json()["message"] == no_user.json()["message"]


@pytest.mark.req("AUTH-04")
def test_me_requires_token(anon):
    assert_error(anon.get("/api/auth/me"), 401, "UNAUTHORIZED")


@pytest.mark.req("AUTH-04")
@pytest.mark.security
def test_tampered_and_alg_none_tokens_rejected():
    token = login(*USER1)
    header, payload, sig = token.split(".")

    # 1) payload의 sub를 다른 사용자로 바꾸고 서명은 그대로 → 서명 불일치
    data = json.loads(base64.urlsafe_b64decode(payload + "=="))
    data["sub"] = "1"
    data["role"] = "admin"
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    assert_error(Client(f"{header}.{forged}.{sig}").get("/api/auth/me"), 401)

    # 2) alg: none 토큰 (서명 없음)
    none_header = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').decode().rstrip("=")
    assert_error(Client(f"{none_header}.{forged}.").get("/api/auth/me"), 401)

    # 3) 형식이 아예 틀린 토큰
    assert_error(Client("garbage").get("/api/auth/me"), 401)


@pytest.mark.req("AUTH-05")
def test_admin_api_forbidden_for_customer(user1):
    assert_error(user1.get("/api/admin/users"), 403, "FORBIDDEN")


@pytest.mark.req("AUTH-05")
def test_admin_api_allowed_for_admin(admin):
    r = admin.get("/api/admin/users")
    assert r.status_code == 200
    emails = [u["email"] for u in r.json()]
    assert ADMIN[0] in emails
    assert all("password_hash" not in u for u in r.json())


@pytest.mark.req("AUTH-04", "SEC-05")
@pytest.mark.security
def test_clock_skew_tolerance_and_limit():
    """iat가 약간 미래인 토큰(서버 시계 오차)은 허용, 크게 미래이거나 만료된 토큰은 거부."""
    import jwt
    from datetime import datetime, timedelta, timezone

    secret = "local-dev-secret-change-me-0123456789"
    if os.getenv("JWT_SECRET") and os.getenv("JWT_SECRET") != secret:
        pytest.skip("서버 JWT_SECRET을 알 수 없는 환경")
    now = datetime.now(timezone.utc)
    make = lambda **kw: jwt.encode({"sub": "2", "role": "customer", "ver": 0, **kw}, secret, algorithm="HS256")  # noqa: E731
    assert Client(make(iat=now + timedelta(seconds=5), exp=now + timedelta(minutes=5))).get("/api/auth/me").status_code == 200
    assert_error(Client(make(iat=now + timedelta(minutes=10), exp=now + timedelta(minutes=20))).get("/api/auth/me"), 401)
    assert_error(Client(make(iat=now - timedelta(hours=2), exp=now - timedelta(minutes=5))).get("/api/auth/me"), 401)
