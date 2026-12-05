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


# ───────────── 2단계 도우미 ─────────────
QA = {"X-QA-Token": QA_TOKEN}


@pytest.fixture
def fresh():
    """재고·쿠폰 같은 공유 데이터를 바꾸는 테스트는 매번 시드 상태에서 시작한다."""
    qa_reset()


def qa(method: str, path: str, **kw) -> requests.Response:
    return requests.request(method, f"{API}/api/qa{path}", headers=QA, timeout=30, **kw)


def new_customer() -> Client:
    email = f"t_{uuid.uuid4().hex[:10]}@example.com"
    r = requests.post(f"{API}/api/auth/register", json={"email": email, "password": "Abcd1234"}, timeout=10)
    assert r.status_code == 201, r.text
    return Client(login(email, "Abcd1234"))


def fill_cart(client: Client, items: dict[str, int]) -> None:
    client.delete("/api/cart")
    for name, qty in items.items():
        r = client.post("/api/cart/items", json={"product_id": product_id(name), "quantity": qty})
        assert r.status_code == 201, r.text


def place_order(client: Client, items: dict[str, int], coupon: str | None = None) -> dict:
    fill_cart(client, items)
    body = {"coupon_code": coupon} if coupon else {}
    r = client.post("/api/orders", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def stock_of(name: str) -> int:
    return requests.get(f"{API}/api/products/{product_id(name)}", timeout=10).json()["stock"]


def assert_integrity() -> None:
    report = qa("GET", "/integrity").json()
    assert report == {"ok": True, "issues": []}, report


# ───────────── 3단계 도우미 ─────────────
def checkout(order_no: str, amount: int, scenario: str = "SUCCESS") -> str:
    """Mock PG 결제창 인증 → payment_key"""
    r = requests.post(f"{API}/api/mock-pg/checkout", json={"order_no": order_no, "amount": amount, "scenario": scenario}, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["payment_key"]


def confirm(client: Client, payment_key: str, order_no: str, amount: int, key: str | None = None) -> requests.Response:
    headers = {"Idempotency-Key": key or f"idem-{uuid.uuid4().hex}"}
    return client.post("/api/payments/confirm", json={"payment_key": payment_key, "order_no": order_no, "amount": amount}, headers=headers)


def pay(client: Client, order: dict, scenario: str = "SUCCESS") -> requests.Response:
    pk = checkout(order["order_no"], order["total_amount"], scenario)
    return confirm(client, pk, order["order_no"], order["total_amount"])


def paid_order(client: Client, items: dict[str, int], coupon: str | None = None) -> tuple[dict, str]:
    order = place_order(client, items, coupon)
    r = pay(client, order)
    assert r.status_code == 200, r.text
    return order, r.json()["payment_key"]


# ───────────── 5단계 도우미 ─────────────
import time  # noqa: E402


def fault(key: str, enabled: bool = True, **params) -> dict:
    r = qa("PUT", f"/faults/{key}", json={"enabled": enabled, "params": params})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def clean_faults():
    """장애 테스트는 반드시 모든 장애를 끈 상태로 끝낸다 (실패해도)."""
    qa("POST", "/faults/reset")
    yield
    qa("POST", "/faults/reset")


def wait_until(fn, timeout: float = 8.0, interval: float = 0.2):
    """비동기(웹훅 등) 결과를 기다린다. 조건이 끝내 거짓이면 마지막 값을 보여주며 실패."""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timeout waiting: last={last!r}")


def order_detail(client: Client, order_no: str) -> dict:
    return client.get(f"/api/orders/{order_no}").json()


def integrity_rules() -> set[str]:
    return {i["rule"] for i in qa("GET", "/integrity").json()["issues"]}
