"""AUTH-06·SEC-05: 로그인 실패 잠금, 로그아웃 시 토큰 무효화, 토큰 변조."""
import base64
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

from conftest import API, Client, assert_error, qa

pytestmark = [pytest.mark.security]
PW = "Abcd1234"
MAX_FAILURES = 5


def register() -> str:
    email = f"s_{uuid.uuid4().hex[:10]}@example.com"
    assert requests.post(f"{API}/api/auth/register", json={"email": email, "password": PW}, timeout=10).status_code == 201
    return email


def try_login(email: str, pw: str) -> requests.Response:
    return requests.post(f"{API}/api/auth/login", json={"email": email, "password": pw}, timeout=30)


@pytest.mark.req("AUTH-06")
def test_lockout_after_consecutive_failures():
    email = register()
    for i in range(MAX_FAILURES):
        assert_error(try_login(email, "Wrong1234"), 401, "UNAUTHORIZED")
    locked = assert_error(try_login(email, PW), 429, "ACCOUNT_LOCKED")  # 맞는 비밀번호도 거부
    assert 0 < locked["detail"]["retry_after_seconds"] <= 300


@pytest.mark.req("AUTH-06")
def test_success_resets_failure_count():
    email = register()
    for _ in range(MAX_FAILURES - 1):
        try_login(email, "Wrong1234")
    assert try_login(email, PW).status_code == 200
    for _ in range(MAX_FAILURES - 1):  # 다시 4번 틀려도 잠기지 않음
        assert try_login(email, "Wrong1234").status_code == 401
    assert try_login(email, PW).status_code == 200


@pytest.mark.req("AUTH-06")
def test_lock_expires():
    email = register()
    for _ in range(MAX_FAILURES):
        try_login(email, "Wrong1234")
    assert try_login(email, PW).status_code == 429
    assert qa("POST", "/login-attempts/expire", params={"email": email}).status_code == 200
    assert try_login(email, PW).status_code == 200


@pytest.mark.req("AUTH-06", "AUTH-03")
def test_lockout_does_not_reveal_account_existence():
    """없는 계정도 똑같이 잠긴다 — 잠금(429) 여부로 가입 여부를 알 수 없다."""
    real, fake = register(), f"nobody-{uuid.uuid4().hex[:8]}@example.com"
    for email in (real, fake):
        codes = [try_login(email, "Wrong1234").status_code for _ in range(MAX_FAILURES + 1)]
        assert codes == [401] * MAX_FAILURES + [429], (email, codes)


@pytest.mark.req("AUTH-06")
def test_concurrent_bruteforce_still_limited():
    """동시에 20번 틀린 비밀번호를 보내도 비밀번호 검증은 정확히 5번만 일어난다 (행 잠금으로 직렬화)."""
    email = register()
    with ThreadPoolExecutor(20) as ex:
        codes = list(ex.map(lambda _: try_login(email, "Wrong1234").status_code, range(20)))
    assert codes.count(401) == MAX_FAILURES and codes.count(429) == 20 - MAX_FAILURES, codes


@pytest.mark.req("AUTH-06")
def test_logout_invalidates_all_tokens():
    email = register()
    t1, t2 = (requests.post(f"{API}/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
              for _ in range(2))
    a, b = Client(t1), Client(t2)
    assert a.get("/api/auth/me").status_code == 200 and b.get("/api/auth/me").status_code == 200
    assert a.post("/api/auth/logout").status_code == 204
    assert_error(a.get("/api/auth/me"), 401)
    assert_error(b.get("/api/auth/me"), 401)  # 다른 기기 토큰도 무효 (모든 기기 로그아웃)
    assert_error(a.post("/api/auth/logout"), 401)  # 폐기된 토큰으로 재로그아웃 불가
    t3 = try_login(email, PW).json()["access_token"]
    assert Client(t3).get("/api/auth/me").status_code == 200


@pytest.mark.req("AUTH-05", "SEC-05")
def test_role_in_token_is_not_trusted():
    """서명이 유효한 토큰의 role을 admin으로 바꿔도 권한은 DB의 role로 판단한다."""
    import jwt
    secret = "local-dev-secret-change-me-0123456789"
    if os.getenv("JWT_SECRET") and os.getenv("JWT_SECRET") != secret:
        pytest.skip("서버 JWT_SECRET을 알 수 없는 환경")
    token = try_login(register(), PW).json()["access_token"]
    payload = jwt.decode(token, secret, algorithms=["HS256"])
    forged = jwt.encode({**payload, "role": "admin"}, secret, algorithm="HS256")
    assert Client(forged).get("/api/auth/me").json()["role"] == "customer"
    assert_error(Client(forged).get("/api/admin/users"), 403)


@pytest.mark.req("AUTH-06")
def test_token_without_version_rejected():
    """로그아웃 기능 이전 형식(ver 없음) 토큰은 폐기 여부를 알 수 없으므로 거부."""
    import jwt
    secret = "local-dev-secret-change-me-0123456789"
    if os.getenv("JWT_SECRET") and os.getenv("JWT_SECRET") != secret:
        pytest.skip("서버 JWT_SECRET을 알 수 없는 환경")
    token = try_login(register(), PW).json()["access_token"]
    payload = jwt.decode(token, secret, algorithms=["HS256"])
    payload.pop("ver")
    assert_error(Client(jwt.encode(payload, secret, algorithm="HS256")).get("/api/auth/me"), 401)


def test_token_payload_has_no_sensitive_data():
    """JWT payload는 누구나 디코딩할 수 있다 — 이메일·비밀번호 해시 등을 넣지 않는다."""
    token = try_login(register(), PW).json()["access_token"]
    data = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
    assert set(data) <= {"sub", "role", "ver", "iat", "exp"}


@pytest.mark.req("AUTH-06")
def test_lockout_cannot_be_bypassed_by_email_case():
    """대소문자를 바꿔 가며 시도해도 같은 계정으로 센다."""
    email = register()
    variants = [email, email.upper(), email.capitalize(), email.swapcase(), email.title()]
    for v in variants:
        assert try_login(v, "Wrong1234").status_code == 401
    assert try_login(email.upper(), PW).status_code == 429
    r = try_login(f" {email} ", PW)  # 공백을 붙이면 형식 오류(422)로 막힘 — 잠금 우회 통로가 아님
    assert r.status_code in (422, 429), r.text
