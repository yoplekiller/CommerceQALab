"""4단계: 토스페이먼츠 Sandbox 연동 (PAY-01, PAY-02, PAY-05) — 실제 토스 테스트 API를 호출한다.

.env에 TOSS_* 테스트 키가 있어 API가 토스를 켰을 때만 실행하고, 없으면(CI 등) 건너뛴다.
결제창 카드 인증은 브라우저에서만 되므로 '승인 성공 → 취소' 전 구간은 수동/브라우저 검증
(docs/changes/2026-12-07_phase4_toss-sandbox.md)이고, 여기서는 토스가 실제로 돌려주는 거절·조회 경로를 확인한다.
"""
import base64
import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from conftest import API, assert_error, confirm, place_order, qa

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
    # 토스 Sandbox는 존재하지 않는 결제키에 두 코드 중 하나를 돌려준다(실측):
    # 2026-12-07 NOT_FOUND_PAYMENT_SESSION, 2026-12-29 NOT_FOUND_PAYMENT. 둘 다 "그런 결제 없음" 의미이므로 모두 허용.
    assert body["detail"]["pg_code"] in ("NOT_FOUND_PAYMENT_SESSION", "NOT_FOUND_PAYMENT")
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


# ───────── 웹훅 ─────────
# 실제 토스 웹훅은 받지 못함(2026-12-07: 개인 개발자 키는 MID가 없어 토스가 보내지 않음) → 같은 형식·서명으로 우리가 보낸다.
# 서명 필수(2026-12-07 사용자 결정): 토스 문서 "모든 웹훅 이벤트에 서명 헤더가 있다".

KST = timezone(timedelta(hours=9))
WEBHOOK = f"{API}/api/webhooks/toss"


def _security_key() -> str:
    """API 컨테이너와 같은 보안 키 — 환경변수, 없으면 저장소 루트 .env에서."""
    key = os.getenv("TOSS_SECURITY_KEY", "")
    env = Path(__file__).resolve().parents[2] / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("TOSS_SECURITY_KEY="):
                key = line.split("=", 1)[1].strip()
    return key


@pytest.fixture(scope="module")
def security_key(toss_config) -> str:
    key = _security_key()
    if not key:
        pytest.skip("TOSS_SECURITY_KEY 없음 — 서명된 웹훅을 만들 수 없음")
    return key


def _toss_event(payment_key: str) -> dict:
    return {"eventType": "PAYMENT_STATUS_CHANGED", "createdAt": "2026-12-07T12:00:00.000000",
            "data": {"paymentKey": payment_key, "orderId": "ORD-FAKE-000001", "status": "DONE", "totalAmount": 1}}


def _signed(body: bytes, key: str, sent: datetime | None = None) -> dict:
    t = (sent or datetime.now(KST)).isoformat(timespec="milliseconds")
    sig = base64.b64encode(hmac.new(key.encode(), body + b":" + t.encode(), hashlib.sha256).digest()).decode()
    return {"Content-Type": "application/json", "tosspayments-webhook-signature": f"v1:{sig}",
            "tosspayments-webhook-transmission-time": t}


def _post(body: bytes, headers: dict | None = None):
    return requests.post(WEBHOOK, data=body, headers=headers or {"Content-Type": "application/json"}, timeout=20)


def _raw(event: dict) -> bytes:
    return json.dumps(event).encode()


@pytest.mark.req("PAY-05")
@pytest.mark.security
def test_webhook_body_is_not_trusted_unknown_payment_ignored(security_key):
    # 서명은 맞고 본문은 'DONE'이라고 주장하지만 토스에 재조회하면 없는 결제 → 아무것도 반영 안 함
    body = _raw(_toss_event(f"tgen_{uuid.uuid4().hex}"))
    r = _post(body, _signed(body, security_key))
    assert r.status_code == 200, r.text
    assert r.json()["result"] == "IGNORED"


@pytest.mark.req("PAY-05")
def test_webhook_same_body_twice_is_processed_once(security_key):
    # 토스 재전송: 본문은 같고 전송 시각·서명은 매번 다르다 → 본문 기준으로 1회만 처리
    body = _raw(_toss_event(f"tgen_{uuid.uuid4().hex}"))
    first = _post(body, _signed(body, security_key)).json()
    second = _post(body, _signed(body, security_key, datetime.now(KST) + timedelta(seconds=2))).json()
    assert first["result"] == "IGNORED" and second["result"] == "DUPLICATE"


@pytest.mark.req("PAY-05")
@pytest.mark.security
def test_webhook_without_signature_rejected(security_key):
    # 처음엔 '서명 없으면 받되 재조회로 방어'였다 → 위조 요청이 토스 조회 API 호출을 유발하는 경로라 막음
    body = _raw(_toss_event(f"tgen_{uuid.uuid4().hex}"))
    assert_error(_post(body), 401, "INVALID_SIGNATURE")
    assert not _event_recorded(body)  # 거부된 요청은 기록·재조회 전에 끝난다


@pytest.mark.req("PAY-05")
@pytest.mark.security
def test_webhook_forged_signature_rejected(security_key):
    body = _raw(_toss_event("tgen_x"))
    assert_error(_post(body, {"Content-Type": "application/json",
                              "tosspayments-webhook-signature": "v1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                              "tosspayments-webhook-transmission-time": datetime.now(KST).isoformat()}),
                 401, "INVALID_SIGNATURE")


@pytest.mark.req("PAY-05")
@pytest.mark.security
def test_webhook_tampered_body_rejected(security_key):
    body = _raw(_toss_event("tgen_x"))
    headers = _signed(body, security_key)
    assert_error(_post(body.replace(b"tgen_x", b"tgen_y"), headers), 401, "INVALID_SIGNATURE")


@pytest.mark.req("PAY-05")
@pytest.mark.security
def test_webhook_stale_transmission_time_rejected(security_key):
    # 서명은 맞지만 10분 전에 보낸 것 = 가로챈 요청 재전송 → 거부 (토스 권장 5분)
    body = _raw(_toss_event("tgen_x"))
    r = _post(body, _signed(body, security_key, datetime.now(KST) - timedelta(minutes=10)))
    assert_error(r, 401, "STALE_WEBHOOK")


def test_webhook_without_payment_key_is_bad_request(security_key):
    body = _raw({"eventType": "PAYMENT_STATUS_CHANGED", "data": {}})
    assert_error(_post(body, _signed(body, security_key)), 400, "BAD_REQUEST")


def _event_recorded(body: bytes) -> bool:
    event_id = "toss_" + hashlib.sha256(body).hexdigest()[:40]
    rows = qa("GET", "/webhook-events").json()
    return any(e.get("event_id") == event_id for e in rows)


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


@pytest.mark.req("PAY-05")
@pytest.mark.security
def test_without_security_key_webhook_is_refused(toss_disabled):
    # 검증할 키가 없으면 어떤 웹훅도 믿지 않는다 (서명 없이 통과하는 경로가 없음)
    assert_error(_post(_raw(_toss_event("tgen_x"))), 503, "TOSS_NOT_CONFIGURED")


@pytest.mark.req("PAY-04", "SEC-03")
def test_without_toss_keys_unknown_payment_cancel_is_404(user1, toss_disabled):
    assert_error(user1.post("/api/payments/tgen_nope/cancel", json={"reason": "r"}), 404, "NOT_FOUND")
