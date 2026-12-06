"""4단계: 토스페이먼츠 Sandbox 연동 (PAY-01, PAY-02, PAY-05) — 실제 토스 테스트 API를 호출한다.

.env에 TOSS_* 테스트 키가 있어 API가 토스를 켰을 때만 실행하고, 없으면(CI 등) 건너뛴다.
결제창 카드 인증은 브라우저에서만 되므로 '승인 성공 → 취소' 전 구간은 수동/브라우저 검증
(docs/changes/2026-12-07_phase4_toss-sandbox.md)이고, 여기서는 토스가 실제로 돌려주는 거절·조회 경로를 확인한다.
"""
import uuid

import pytest
import requests

from conftest import API, assert_error, confirm, place_order

pytestmark = [pytest.mark.usefixtures("fresh"), pytest.mark.toss_sandbox]


@pytest.fixture(scope="module")
def toss_config(user1_token):
    r = requests.get(f"{API}/api/payments/config", headers={"Authorization": f"Bearer {user1_token}"}, timeout=10)
    assert r.status_code == 200, r.text
    cfg = r.json()
    if not cfg["toss"]["enabled"]:
        pytest.skip("토스 테스트 키 없음 (TOSS_CLIENT_KEY / TOSS_SECRET_KEY)")
    return cfg


@pytest.mark.req("PAY-01")
@pytest.mark.security
def test_config_gives_public_client_key_only(user1, toss_config):
    r = user1.get("/api/payments/config")
    assert toss_config["toss"]["client_key"].startswith("test_ck_")  # 테스트 키만 (라이브 키 금지)
    assert "_sk_" not in r.text and "secret" not in r.text.lower()  # 시크릿 키는 절대 안 내려감


def test_config_requires_login(anon):
    assert_error(anon.get("/api/payments/config"), 401)


@pytest.mark.req("PAY-01")
def test_unknown_toss_payment_key_is_rejected_by_real_toss(user1, toss_config):
    order = place_order(user1, {"무선 이어폰": 1})
    r = confirm(user1, f"tgen_{uuid.uuid4().hex}", order["order_no"], order["total_amount"])
    body = assert_error(r, 400, "PG_ERROR")
    # 토스 Sandbox가 실제로 돌려준 코드 (2026-12-07 실측). 문서 예상 NOT_FOUND_PAYMENT가 아니라 결제 '세션'이 없다는 코드
    assert body["detail"]["pg_code"] == "NOT_FOUND_PAYMENT_SESSION"
    # 결제수단 문제(거절)가 아니라 요청 오류 → 주문 상태는 그대로, 결제 기록도 안 남김
    detail = user1.get(f"/api/orders/{order['order_no']}").json()
    assert detail["status"] == "PENDING_PAYMENT" and detail["payments"] == []


@pytest.mark.req("PAY-02")
@pytest.mark.security
def test_tampered_amount_is_blocked_before_calling_toss(user1, toss_config):
    order = place_order(user1, {"무선 이어폰": 1})
    r = confirm(user1, f"tgen_{uuid.uuid4().hex}", order["order_no"], 100)
    assert_error(r, 400, "AMOUNT_MISMATCH")  # PG_ERROR가 아님 = 토스까지 가지 않음


@pytest.mark.req("PAY-01")
def test_mock_payments_still_work_when_toss_enabled(user1, toss_config):
    from conftest import pay

    order = place_order(user1, {"무선 이어폰": 1})
    r = pay(user1, order)
    assert r.status_code == 200 and r.json()["provider"] == "MOCK"


# ───────── 웹훅 (외부 URL이 없어 토스가 직접 보내지는 못함 → 같은 형식으로 우리가 보낸다) ─────────

def _toss_event(payment_key: str) -> dict:
    return {"eventType": "PAYMENT_STATUS_CHANGED", "createdAt": "2026-12-07T12:00:00.000000",
            "data": {"paymentKey": payment_key, "orderId": "ORD-FAKE-000001", "status": "DONE", "totalAmount": 1}}


@pytest.mark.req("PAY-05")
@pytest.mark.security
def test_webhook_body_is_not_trusted_unknown_payment_ignored(toss_config):
    # 본문은 'DONE'이라고 주장하지만 토스에 재조회하면 없는 결제 → 아무것도 반영 안 함
    r = requests.post(f"{API}/api/webhooks/toss", json=_toss_event(f"tgen_{uuid.uuid4().hex}"), timeout=20)
    assert r.status_code == 200, r.text
    assert r.json()["result"] == "IGNORED"


@pytest.mark.req("PAY-05")
def test_webhook_same_body_twice_is_processed_once(toss_config):
    body = _toss_event(f"tgen_{uuid.uuid4().hex}")
    first = requests.post(f"{API}/api/webhooks/toss", json=body, timeout=20).json()
    second = requests.post(f"{API}/api/webhooks/toss", json=body, timeout=20).json()
    assert first["result"] == "IGNORED" and second["result"] == "DUPLICATE"


@pytest.mark.req("PAY-05")
@pytest.mark.security
def test_webhook_forged_signature_rejected(toss_config):
    r = requests.post(f"{API}/api/webhooks/toss", json=_toss_event("tgen_x"), timeout=10, headers={
        "tosspayments-webhook-signature": "v1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        "tosspayments-webhook-transmission-time": "2026-12-07T12:00:00.000+09:00"})
    assert_error(r, 401, "INVALID_SIGNATURE")


def test_webhook_without_payment_key_is_bad_request(toss_config):
    r = requests.post(f"{API}/api/webhooks/toss", json={"eventType": "PAYMENT_STATUS_CHANGED", "data": {}}, timeout=10)
    assert_error(r, 400, "BAD_REQUEST")


@pytest.mark.req("PAY-05")
def test_reconcile_covers_toss_without_breaking(admin, toss_config):
    # Mock + Toss 두 PG를 모두 대사한다. 토스에 없는 주문은 조회 404 → 건너뜀 (오류 아님)
    place_order(admin, {"무선 이어폰": 1})  # 최근 결제 전 주문 → 토스 대사 대상
    r = admin.post("/api/admin/jobs/reconcile")
    assert r.status_code == 200, r.text
    assert r.json()["fixed"] == []


# ───────── 토스 키가 없을 때 (CI 기본) ─────────

@pytest.fixture
def toss_disabled(user1_token):
    r = requests.get(f"{API}/api/payments/config", headers={"Authorization": f"Bearer {user1_token}"}, timeout=10)
    if r.json()["toss"]["enabled"]:
        pytest.skip("토스 키가 설정된 환경")


@pytest.mark.req("PAY-01")
def test_without_toss_keys_order_checks_run_first_then_pg_error(user1, toss_disabled):
    # 2026-12-07 CI에서 발견: PG를 고르는 시점에 400을 내서 주문·금액 검사보다 먼저 실패했음
    order = place_order(user1, {"무선 이어폰": 1})
    assert_error(confirm(user1, "tgen_x", order["order_no"], 100), 400, "AMOUNT_MISMATCH")
    body = assert_error(confirm(user1, "tgen_x", order["order_no"], order["total_amount"]), 400, "PG_ERROR")
    assert body["detail"]["pg_code"] == "TOSS_NOT_CONFIGURED"
    assert user1.get(f"/api/orders/{order['order_no']}").json()["status"] == "PENDING_PAYMENT"


@pytest.mark.req("PAY-04", "SEC-03")
def test_without_toss_keys_unknown_payment_cancel_is_404(user1, toss_disabled):
    assert_error(user1.post("/api/payments/tgen_nope/cancel", json={"reason": "r"}), 404, "NOT_FOUND")
