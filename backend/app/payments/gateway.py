"""PG 선택 (PAY-01). MockPG와 TossPG를 함께 쓴다.

- 새 결제창: PG_PROVIDER(mock | toss)가 화면의 기본 결제 방식을 정한다.
- 이미 있는 결제(승인·취소·웹훅·대사): 결제가 어느 PG 것인지로 고른다. Mock 결제키는 'mock_'로 시작한다.
  → PG_PROVIDER를 toss로 바꿔도 Mock으로 만든 결제를 취소·대사할 수 있고, 장애 주입 시나리오는 계속 Mock으로 돌린다.
"""
from ..config import settings
from .base import PgError
from .mock_pg import MockPG
from .toss_pg import TossPG

MOCK_KEY_PREFIX = "mock_"


class UnconfiguredTossPG:
    """토스 키가 없을 때의 토스 자리. 고르는 시점이 아니라 '호출할 때' 실패한다.
    → 결제 존재·소유자·금액 검사가 항상 먼저 돈다(2026-12-07 CI: 고르는 시점에 400을 내서
      없는 결제 취소가 404 대신 400이 됨 — 키가 있는 로컬에서는 안 보였던 버그)."""
    provider = "TOSS"

    def _fail(self, *_args, **_kwargs):
        raise PgError("TOSS_NOT_CONFIGURED", "토스 결제가 설정되지 않았습니다 (TOSS_SECRET_KEY)")

    confirm = cancel = get = find_by_order = _fail


def _toss():
    return TossPG() if settings.toss_secret_key else UnconfiguredTossPG()


def toss_enabled() -> bool:
    return bool(settings.toss_secret_key and settings.toss_client_key)


def get_gateway(provider: str | None = None):
    name = (provider or settings.pg_provider).lower()
    if name == "mock":
        return MockPG()
    if name == "toss":
        return _toss()
    raise RuntimeError(f"지원하지 않는 PG: {name} (mock | toss)")


def gateway_for_key(payment_key: str):
    return MockPG() if payment_key.startswith(MOCK_KEY_PREFIX) else _toss()


def gateway_for_provider(provider: str):
    """Payment.provider 값(MOCK | TOSS)으로 고른다."""
    return get_gateway(provider.lower())


def all_gateways() -> list:
    """대사용: 설정된 PG 전부."""
    return [MockPG()] + ([TossPG()] if settings.toss_secret_key else [])
