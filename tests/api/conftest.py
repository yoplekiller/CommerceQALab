import os
import uuid

import pytest
import requests

API = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")
QA_TOKEN = os.getenv("QA_TOKEN", "local-qa-token")

ADMIN = ("admin@example.com", "Admin1234")
USER1 = ("user1@example.com", "User1234")
USER2 = ("user2@example.com", "User1234")

try:
    import allure
except ImportError:  # allure 없이도 실행 가능
    allure = None


class Client:
    """API 호출 도우미. 토큰을 넣으면 Authorization 헤더를 붙인다."""

    def __init__(self, token: str | None = None):
        self.s = requests.Session()
        if token:
            self.s.headers["Authorization"] = f"Bearer {token}"

    def __getattr__(self, method):
        return lambda path, **kw: self.s.request(method.upper(), f"{API}{path}", timeout=10, **kw)


def login(email: str, password: str) -> str:
    r = requests.post(f"{API}/api/auth/login", json={"email": email, "password": password}, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def qa_reset() -> None:
    r = requests.post(f"{API}/api/qa/reset", headers={"X-QA-Token": QA_TOKEN}, timeout=30)
    assert r.status_code == 200, r.text


@pytest.fixture(scope="session", autouse=True)
def _fresh_data():
    """세션 시작 시 한 번 초기화해 시드 데이터에 기대는 테스트를 결정적으로 만든다."""
    qa_reset()


@pytest.fixture(autouse=True)
def _requirement_labels(request):
    if allure:
        for m in request.node.iter_markers("req"):
            for rid in m.args:
                allure.dynamic.tag(rid)
                allure.dynamic.label("requirement", rid)


@pytest.fixture
def anon() -> Client:
    return Client()


@pytest.fixture(scope="session")
def user1_token() -> str:
    return login(*USER1)


@pytest.fixture(scope="session")
def user2_token() -> str:
    return login(*USER2)


@pytest.fixture
def user1(user1_token) -> Client:
    c = Client(user1_token)
    c.delete("/api/cart")  # 테스트마다 빈 장바구니에서 시작
    return c


@pytest.fixture
def user2(user2_token) -> Client:
    c = Client(user2_token)
    c.delete("/api/cart")
    return c


@pytest.fixture
def admin() -> Client:
    return Client(login(*ADMIN))


@pytest.fixture
def new_email() -> str:
    return f"t_{uuid.uuid4().hex[:10]}@example.com"


def product_id(name: str) -> int:
    r = requests.get(f"{API}/api/products", params={"q": name, "size": 100}, timeout=10)
    matches = [p for p in r.json()["items"] if p["name"] == name]
    assert matches, f"시드 상품 없음: {name}"
    return matches[0]["id"]


def assert_error(r: requests.Response, status: int, code: str | None = None) -> dict:
    """공통 에러 형식 {code, message, detail}까지 함께 확인한다."""
    assert r.status_code == status, f"{r.status_code} {r.text}"
    body = r.json()
    assert set(body) >= {"code", "message", "detail"}, body
    if code:
        assert body["code"] == code, body
    return body
