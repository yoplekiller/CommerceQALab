"""ORD-05 결제창 연장 계산 단위 테스트 — API 테스트로는 '생성 + 20분 상한'에 닿는 상황(오래된 주문)을 만들 수 없어 여기서 확인.
API 동작(만료 주문 거부·IDOR 등)은 tests/api/test_payment_window.py."""
from datetime import datetime, timedelta, timezone

from app.services.orders import extended_expiry

T0 = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)  # 주문 생성
M = timedelta(minutes=1)


def test_fresh_order_gets_15_minutes_from_now():
    assert extended_expiry(T0, T0 + 5 * M, T0 + 1 * M) == T0 + 16 * M


def test_capped_at_created_plus_20_minutes():
    # 생성 4분 뒤 결제창 → 지금+15 = 19분 (상한 안), 생성 10분 뒤 다시 → 25분이 아니라 20분
    assert extended_expiry(T0, T0 + 5 * M, T0 + 4 * M) == T0 + 19 * M
    assert extended_expiry(T0, T0 + 19 * M, T0 + 10 * M) == T0 + 20 * M


def test_never_shortens_existing_deadline():
    # 상한보다 이미 늦은 기한(설정 변경 등)은 그대로 — 연장 API가 기한을 앞당기는 일은 없다
    assert extended_expiry(T0, T0 + 30 * M, T0 + 1 * M) == T0 + 30 * M
