"""7단계 QA 데이터 셋업 API (QA-08) — 외부 QA 도구(CommerceQAToolkit)가 쓰는 입구.

핵심 검증: 셋업 API로 만든 데이터도 **실제 흐름과 같은 규칙**을 거친다 (재고 예약·원장·쿠폰·결제·장애 주입),
그래서 만든 직후와 상태 진행·환불 후에도 정합성 검사가 통과해야 한다.
"""
import uuid

import pytest

from conftest import assert_error, assert_integrity, fault, integrity_rules, product_id, qa, stock_of

pytestmark = pytest.mark.req("QA-08")


def _user() -> int:
    r = qa("POST", "/users", json={"email": f"qa+{uuid.uuid4().hex[:8]}@test.local", "name": "qa"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _order(user_id: int, items: dict[str, int], **extra):
    body = {"user_id": user_id, "items": [{"product_id": product_id(n), "quantity": q} for n, q in items.items()], **extra}
    return qa("POST", "/orders", json=body)


def test_create_user_accepts_test_domain_and_rejects_duplicate():
    email = f"qa+{uuid.uuid4().hex[:8]}@test.local"  # 공개 가입(EmailStr)은 .local을 거부한다
    r = qa("POST", "/users", json={"email": email})
    assert r.status_code == 201 and r.json()["role"] == "customer"
    assert_error(qa("POST", "/users", json={"email": email.upper()}), 409, "EMAIL_TAKEN")
    assert qa("POST", "/users", json={"email": "not-an-email"}).status_code == 422


def test_order_goes_through_real_flow_and_is_paid(fresh):
    before = stock_of("무선 이어폰")
    r = _order(_user(), {"무선 이어폰": 2})
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["status"] == "PAID" and o["total_amount"] == 178000
    assert [p["status"] for p in o["payments"]] == ["DONE"] and o["payments"][0]["amount"] == 178000
    assert [h["to_status"] for h in o["history"]] == ["PENDING_PAYMENT", "PAID"]
    assert stock_of("무선 이어폰") == before - 2
    moves = qa("GET", f"/stock-movements/{product_id('무선 이어폰')}").json()
    assert moves[-1]["delta"] == -2 and moves[-1]["reason"] == "RESERVE"
    assert_integrity()


def test_order_without_payment_stays_pending(fresh):
    o = _order(_user(), {"주방 세제": 1}, pay=False).json()
    assert o["status"] == "PENDING_PAYMENT" and o["payments"] == []
    assert_integrity()


def test_duplicate_lines_are_summed_like_cart():
    uid = _user()
    pid = product_id("주방 세제")
    r = qa("POST", "/orders", json={"user_id": uid, "items": [{"product_id": pid, "quantity": 1}, {"product_id": pid, "quantity": 2}]})
    assert r.status_code == 201, r.text
    assert [(i["product_id"], i["quantity"]) for i in r.json()["items"]] == [(pid, 3)]


def test_issued_coupon_applies_rules_and_is_single_use(fresh):
    code = qa("POST", "/coupons", json={"discount_type": "PERCENT", "value": 10, "max_discount": 5000}).json()["code"]
    o = _order(_user(), {"무선 이어폰": 1}, coupon_code=code).json()
    # 89,000 × 10% = 8,900 → 상한 5,000 (CPN-01)
    assert o["discount_amount"] == 5000 and o["total_amount"] == 84000 and o["coupon_code"] == code
    assert_error(_order(_user(), {"무선 이어폰": 1}, coupon_code=code), 409, "COUPON_EXHAUSTED")
    assert_integrity()


def test_coupon_validation():
    assert qa("POST", "/coupons", json={"discount_type": "PERCENT", "value": 150}).status_code == 422
    assert qa("POST", "/coupons", json={"discount_type": "BOGO", "value": 1}).status_code == 422


def test_stock_rules_still_apply(fresh):
    uid = _user()
    assert_error(_order(uid, {"한정 수량 키보드": 4}), 409, "OUT_OF_STOCK")
    assert_error(_order(uid, {"품절 테스트 상품": 1}), 409, "OUT_OF_STOCK")
    assert_error(qa("POST", "/orders", json={"user_id": uid, "items": [{"product_id": 999999, "quantity": 1}]}), 404)
    assert_error(qa("POST", "/orders", json={"user_id": 999999, "items": [{"product_id": product_id('주방 세제'), "quantity": 1}]}), 404)
    assert stock_of("한정 수량 키보드") == 3
    assert_integrity()


def test_declined_payment_is_returned_not_hidden(fresh):
    r = _order(_user(), {"주방 세제": 1}, pay_scenario="REJECT_CARD_PAYMENT")
    assert_error(r, 400, "PAYMENT_DECLINED")
    assert_integrity()


def test_fault_injection_applies_to_setup_orders(fresh, clean_faults):
    """셋업 API도 지름길이 아니다: 결제 장애를 켜면 같은 장애가 난다 (망취소로 돈은 안 빠짐)."""
    fault("payment.fail_after_approval", compensate=True)
    assert_error(_order(_user(), {"주방 세제": 1}), 500, "PAYMENT_ROLLED_BACK")
    assert_integrity()


def test_status_progress_then_refund_rules(fresh):
    uid = _user()
    o = _order(uid, {"그릭 요거트": 2}).json()
    for s in ("PREPARING", "SHIPPED", "DELIVERED"):
        assert qa("POST", f"/orders/{o['order_no']}/transition", json={"status": s}).status_code == 200
    assert qa("GET", f"/orders/{o['order_no']}").json()["status"] == "DELIVERED"
    # 출고 준비 이후엔 환불 불가 (PAY-04, 상태 머신)
    assert_error(qa("POST", f"/orders/{o['order_no']}/refund", json={}), 409, "NOT_CANCELLABLE")
    assert_integrity()


def test_refund_goes_through_payment_cancel(fresh):
    before = stock_of("그릭 요거트")
    o = _order(_user(), {"그릭 요거트": 2}).json()
    r = qa("POST", f"/orders/{o['order_no']}/refund", json={"reason": "테스트"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "CANCELLED" and d["payments"][0]["status"] == "CANCELED"
    assert stock_of("그릭 요거트") == before
    assert_integrity()  # qa/transition으로 PAID→CANCELLED를 하면 STATE_MISMATCH가 남는다 (아래 테스트)
    assert_error(qa("POST", f"/orders/{o['order_no']}/refund", json={}), 409, "NOT_CANCELLABLE")
    pending = _order(_user(), {"주방 세제": 1}, pay=False).json()
    assert_error(qa("POST", f"/orders/{pending['order_no']}/refund", json={}), 409, "NOT_CANCELLABLE")


def test_why_refund_endpoint_exists(fresh):
    """근거 기록: 상태만 바꾸는 전이로 결제된 주문을 취소하면 결제는 DONE으로 남아 정합성 검사가 잡는다."""
    o = _order(_user(), {"주방 세제": 1}).json()
    assert qa("POST", f"/orders/{o['order_no']}/transition", json={"status": "CANCELLED"}).status_code == 200
    assert "STATE_MISMATCH" in integrity_rules()


def test_set_stock_writes_ledger(fresh):
    pid = product_id("블루투스 스피커")
    r = qa("PUT", f"/products/{pid}/stock", json={"stock": 0})
    assert r.status_code == 200 and r.json()["delta"] == -30
    assert stock_of("블루투스 스피커") == 0
    moves = qa("GET", f"/stock-movements/{pid}").json()
    assert moves[-1] == {"delta": -30, "reason": "ADJUST", "order_id": None, "memo": "QA 도구 재고 설정"}
    assert qa("PUT", f"/products/{pid}/stock", json={"stock": -1}).status_code == 422
    assert_error(qa("PUT", "/products/999999/stock", json={"stock": 1}), 404)
    assert_integrity()
