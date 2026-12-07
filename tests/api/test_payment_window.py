"""ORD-05: 외부 결제창(토스)을 열기 직전 결제 기한 연장.

배경(2026-12-07 실결제): 주문 결제 기한 5분 < 카드사 앱 인증 시간 → 인증을 마쳤는데 주문이 먼저 만료돼 실패 2회.
규칙: 지금+15분으로 늘리되 주문 생성+20분 상한, 줄이지 않음, 만료·결제된 주문은 살리지 않음.
"""
from datetime import datetime, timedelta, timezone

import pytest

from conftest import assert_error, paid_order, place_order, qa

pytestmark = [pytest.mark.usefixtures("fresh"), pytest.mark.req("ORD-05")]

WINDOW = timedelta(minutes=15)
CAP = timedelta(minutes=20)
SLACK = timedelta(seconds=30)  # 테스트 실행·WSL 시계 오차 여유


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _open(client, order_no: str):
    return client.post(f"/api/orders/{order_no}/payment-window")


def test_extends_deadline_to_15_minutes(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    before = _t(order["expires_at"])
    r = _open(user1, order["order_no"])
    assert r.status_code == 200, r.text
    after = _t(r.json()["expires_at"])
    now = datetime.now(timezone.utc)
    assert after > before + timedelta(minutes=5)  # 기본 5분보다 확실히 늘어남
    assert abs(after - (now + WINDOW)) < SLACK


def test_repeated_calls_never_exceed_cap(user1):
    # 반복 호출로 재고를 무한히 묶을 수 없다: 주문 생성 + 20분이 상한
    order = place_order(user1, {"무선 이어폰": 1})
    cap = _t(order["created_at"]) + CAP
    for _ in range(3):
        r = _open(user1, order["order_no"])
        assert r.status_code == 200
        assert _t(r.json()["expires_at"]) <= cap + timedelta(seconds=1)


def test_extended_order_survives_expiry_job(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    _open(user1, order["order_no"])
    assert order["order_no"] not in qa("POST", "/jobs/expire-orders").json()["expired"]
    assert user1.get(f"/api/orders/{order['order_no']}").json()["status"] == "PENDING_PAYMENT"


def test_expired_order_is_not_revived(user1):
    # 만료 배치가 이미 재고를 돌려줬을 수 있으므로 기한을 되살리지 않는다
    order = place_order(user1, {"무선 이어폰": 1})
    qa("POST", f"/orders/{order['order_no']}/expire-now")
    assert_error(_open(user1, order["order_no"]), 409, "ORDER_EXPIRED")


def test_paid_order_rejected(user1):
    order, _ = paid_order(user1, {"무선 이어폰": 1})
    body = assert_error(_open(user1, order["order_no"]), 409, "ORDER_NOT_PAYABLE")
    assert body["detail"]["status"] == "PAID"


@pytest.mark.security
def test_other_users_order_is_404(user1, user2):
    order = place_order(user1, {"무선 이어폰": 1})
    before = order["expires_at"]
    assert_error(_open(user2, order["order_no"]), 404, "NOT_FOUND")  # IDOR: 남의 주문 기한을 늘릴 수 없다
    assert user1.get(f"/api/orders/{order['order_no']}").json()["expires_at"] == before
