"""결제·웹훅·재고 장애 주입과 복구 (QA-04, QA-05, PAY-05, PAY-07)."""
import concurrent.futures as cf

import pytest

from conftest import (Client, assert_error, assert_integrity, checkout, confirm, fault, fill_cart, integrity_rules,
                      new_customer, order_detail, pay, place_order, qa, stock_of, wait_until)

pytestmark = pytest.mark.usefixtures("fresh", "clean_faults")


def pg_tx(pk):
    return qa("GET", f"/mock-pg/{pk}").json()


def events(pk):
    return qa("GET", "/webhook-events", params={"payment_key": pk}).json()


# ── 결제 ─────────────────────────────────────────

@pytest.mark.req("QA-04", "PAY-01")
def test_forced_decline_overrides_success_card(user1):
    fault("payment.decline", code="INSUFFICIENT_BALANCE")
    order = place_order(user1, {"무선 이어폰": 1})
    body = assert_error(pay(user1, order, "SUCCESS"), 400, "PAYMENT_DECLINED")
    assert body["detail"]["pg_code"] == "INSUFFICIENT_BALANCE"
    assert order_detail(user1, order["order_no"])["status"] == "PAYMENT_FAILED"


@pytest.mark.req("QA-04", "PAY-07")
def test_db_failure_after_approval_is_compensated(user1):
    """PG 승인 성공 → 우리 DB 반영 실패 → 망취소 → 고객 돈은 돌려받고 주문은 결제 전 그대로."""
    fault("payment.fail_after_approval", compensate=True)
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    assert_error(confirm(user1, pk, order["order_no"], order["total_amount"]), 500, "PAYMENT_ROLLED_BACK")

    assert pg_tx(pk)["status"] == "CANCELED"  # PG 쪽 승인이 취소됨
    detail = order_detail(user1, order["order_no"])
    assert detail["status"] == "PENDING_PAYMENT" and detail["payments"] == []
    # 늦게 온 승인 웹훅도 주문을 결제 완료로 바꾸지 않는다 (PG 재조회 결과가 CANCELED)
    wait_until(lambda: len(events(pk)) >= 2)
    assert order_detail(user1, order["order_no"])["status"] == "PENDING_PAYMENT"
    assert_integrity()

    qa("POST", "/faults/reset")
    assert pay(user1, order).status_code == 200  # 장애 해제 후 정상 결제


@pytest.mark.req("QA-04", "PAY-05")
def test_db_failure_without_compensation_recovered_by_webhook(user1):
    fault("payment.fail_after_approval", compensate=False)
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    assert_error(confirm(user1, pk, order["order_no"], order["total_amount"]), 500, "PAYMENT_PROCESSING_ERROR")
    assert pg_tx(pk)["status"] == "DONE"  # 돈은 빠져나감

    # 웹훅이 PG 상태를 보고 누락된 승인을 반영
    wait_until(lambda: order_detail(user1, order["order_no"])["status"] == "PAID")
    assert events(pk)[0]["process_status"] == "APPLIED"
    assert order_detail(user1, order["order_no"])["history"][-1]["reason"] == "SYNC:WEBHOOK"
    assert_integrity()


@pytest.mark.req("QA-05", "PAY-05")
def test_dropped_webhook_recovered_by_reconcile(user1):
    fault("payment.fail_after_approval", compensate=False)
    fault("webhook.drop")
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    confirm(user1, pk, order["order_no"], order["total_amount"])
    assert events(pk) == []
    assert order_detail(user1, order["order_no"])["status"] == "PENDING_PAYMENT"  # PG는 DONE, 우리는 대기 = 불일치

    fixed = qa("POST", "/jobs/reconcile").json()["fixed"]
    assert fixed == [{"order_no": order["order_no"], "payment_key": pk, "result": "APPLIED", "note": "누락된 승인을 반영"}]
    assert order_detail(user1, order["order_no"])["status"] == "PAID"
    assert qa("POST", "/jobs/reconcile").json()["fixed"] == []  # 두 번 돌려도 그대로
    assert_integrity()


@pytest.mark.req("QA-05", "PAY-05")
def test_orphan_approval_on_expired_order_is_refunded(user1):
    """승인은 됐는데 반영 전 주문이 만료·취소됨 → 대사가 PG에 자동 환불."""
    fault("payment.fail_after_approval", compensate=False)
    fault("webhook.drop")
    before = stock_of("무선 이어폰")
    order = place_order(user1, {"무선 이어폰": 1})
    pk = checkout(order["order_no"], order["total_amount"])
    confirm(user1, pk, order["order_no"], order["total_amount"])
    qa("POST", f"/orders/{order['order_no']}/expire-now")
    qa("POST", "/jobs/expire-orders")
    assert order_detail(user1, order["order_no"])["status"] == "CANCELLED"

    fixed = qa("POST", "/jobs/reconcile").json()["fixed"]
    assert fixed[0]["note"].startswith("AUTO_REFUND")
    assert pg_tx(pk)["status"] == "CANCELED"
    assert stock_of("무선 이어폰") == before
    assert_integrity()


@pytest.mark.req("QA-05")
def test_state_mismatch_detected_and_fixed(user1):
    fault("payment.skip_order_update")
    fault("webhook.drop")
    order = place_order(user1, {"무선 이어폰": 1})
    assert pay(user1, order).status_code == 200  # 결제는 DONE
    assert order_detail(user1, order["order_no"])["status"] == "PENDING_PAYMENT"
    assert {"STATE_MISMATCH"} <= integrity_rules()

    qa("POST", "/faults/reset")
    assert qa("POST", "/jobs/reconcile").json()["fixed"][0]["result"] == "APPLIED"
    assert order_detail(user1, order["order_no"])["status"] == "PAID"
    assert_integrity()


@pytest.mark.req("QA-04", "PAY-03", "SEC-06")
@pytest.mark.security
def test_duplicate_guard_off_allows_double_charge_and_integrity_catches_it(user1):
    """[취약 모드] 중복 결제 방어를 끄면 이중 청구가 실제로 발생하고, 정합성 검사가 잡아낸다."""
    order = place_order(user1, {"무선 이어폰": 1})
    assert pay(user1, order).status_code == 200
    assert_error(pay(user1, order), 409, "ALREADY_PAID")  # 기본: 방어됨

    fault("payment.duplicate_guard_off")
    assert pay(user1, order).status_code == 200  # 같은 주문에 두 번째 결제 성공 = 이중 청구
    assert len(order_detail(user1, order["order_no"])["payments"]) == 2
    assert "INT-02" in integrity_rules()


# ── 웹훅 ─────────────────────────────────────────

@pytest.mark.req("QA-05", "PAY-05")
def test_duplicate_webhooks_processed_once(user1):
    fault("webhook.duplicate", times=3)
    order = place_order(user1, {"무선 이어폰": 1})
    pk = pay(user1, order).json()["payment_key"]
    ev = wait_until(lambda: (e := events(pk)) and e[0]["received_count"] == 3 and e)
    assert len(ev) == 1  # 이벤트 행은 1개, 수신 횟수만 3
    assert ev[0]["process_status"] == "IGNORED" and ev[0]["note"] == "ALREADY_APPLIED"
    assert len(order_detail(user1, order["order_no"])["payments"]) == 1
    assert_integrity()


@pytest.mark.req("QA-05", "PAY-05")
def test_delayed_webhook_eventually_fixes_mismatch(user1):
    fault("payment.skip_order_update")
    fault("webhook.delay", delay_ms=1500)
    order = place_order(user1, {"무선 이어폰": 1})
    pay(user1, order)
    assert order_detail(user1, order["order_no"])["status"] == "PENDING_PAYMENT"  # 아직 웹훅 전
    wait_until(lambda: order_detail(user1, order["order_no"])["status"] == "PAID", timeout=6)
    assert_integrity()


@pytest.mark.req("PAY-05", "SEC-04")
@pytest.mark.security
@pytest.mark.parametrize("sig", [None, "deadbeef"])
def test_forged_webhook_rejected(sig):
    headers = {"X-Mock-Signature": sig} if sig else {}
    r = Client().post("/api/webhooks/mock-pg", json={"event_id": "evt_forged", "data": {"payment_key": "x", "status": "DONE"}},
                      headers=headers)
    assert_error(r, 401, "INVALID_SIGNATURE")


@pytest.mark.req("PAY-05")
def test_refund_webhook_is_consistent(user1):
    order = place_order(user1, {"무선 이어폰": 1})
    pk = pay(user1, order).json()["payment_key"]
    user1.post(f"/api/payments/{pk}/cancel", json={"reason": "x", "cancel_amount": 1000})
    # 두 이벤트가 '처리 완료'될 때까지 (도착만 하고 RECEIVED인 상태를 잡지 않도록)
    ev = wait_until(lambda: (e := events(pk)) and len(e) == 2 and all(x["process_status"] != "RECEIVED" for x in e) and e)
    assert [e["status"] for e in ev] == ["DONE", "PARTIAL_CANCELED"]
    assert all(e["process_status"] == "IGNORED" for e in ev)


# ── 재고 ─────────────────────────────────────────

@pytest.mark.req("QA-05", "STK-01", "SEC-06")
@pytest.mark.security
def test_unsafe_reservation_reproduces_overselling():
    """[취약 모드] 잠금 없는 재고 차감 → 동시 주문에서 초과 판매가 실제로 발생하고 정합성 검사가 잡는다."""
    clients = [new_customer() for _ in range(8)]
    for c in clients:
        fill_cart(c, {"한정 수량 키보드": 1})  # 재고 3
    fault("stock.unsafe_reservation", delay_ms=400)
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda c: c.post("/api/orders", json={}), clients))
    created = sum(r.status_code == 201 for r in results)
    assert created > 3, [r.status_code for r in results]  # 재고 3개인데 3건 넘게 팔림
    assert "INT-01" in integrity_rules()  # 재고 ≠ 원장 합계 (lost update)


@pytest.mark.req("STK-01", "QA-06")
def test_after_disabling_unsafe_mode_no_overselling():
    fault("stock.unsafe_reservation", enabled=False)
    clients = [new_customer() for _ in range(8)]
    for c in clients:
        fill_cart(c, {"한정 수량 키보드": 1})
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda c: c.post("/api/orders", json={}), clients))
    assert sum(r.status_code == 201 for r in results) == 3
    assert_integrity()
