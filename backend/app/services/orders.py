"""주문 생성 · 상태 전이 · 재고 예약/복구 · 결제 만료 (docs/04_STATE_MACHINE.md)."""
import secrets
import time
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import faults
from ..config import settings
from ..errors import AppError
from ..models import (CartItem, Coupon, CouponRedemption, Order, OrderItem, OrderStatusHistory, Payment,
                      PaymentCancel, Product, StockMovement, User, utcnow)
from ..security_events import detected_attack
from .coupons import calc_discount, check_coupon

PENDING_PAYMENT = "PENDING_PAYMENT"
PAYMENT_FAILED = "PAYMENT_FAILED"
PAID = "PAID"
PARTIALLY_CANCELLED = "PARTIALLY_CANCELLED"
PREPARING = "PREPARING"
SHIPPED = "SHIPPED"
DELIVERED = "DELIVERED"
CANCELLED = "CANCELLED"
ALL_STATUSES = [PENDING_PAYMENT, PAYMENT_FAILED, PAID, PARTIALLY_CANCELLED, PREPARING, SHIPPED, DELIVERED, CANCELLED]

# 허용 전이표 — docs/04_STATE_MACHINE.md 표와 1:1로 맞춘다. 여기 없는 전이는 409.
ALLOWED: dict[str, set[str]] = {
    PENDING_PAYMENT: {PAYMENT_FAILED, PAID, CANCELLED},
    PAYMENT_FAILED: {PENDING_PAYMENT, CANCELLED},
    PAID: {PARTIALLY_CANCELLED, PREPARING, CANCELLED},
    PARTIALLY_CANCELLED: {PARTIALLY_CANCELLED, PREPARING, CANCELLED},
    PREPARING: {SHIPPED},
    SHIPPED: {DELIVERED},
    DELIVERED: set(),
    CANCELLED: set(),
}
BEFORE_PAYMENT = {PENDING_PAYMENT, PAYMENT_FAILED}


def _order_no() -> str:
    # 토스 orderId 규칙(영문·숫자·-·_, 6~64자)에 맞춘다
    return f"ORD-{utcnow():%Y%m%d}-{secrets.token_hex(5).upper()}"


def create_order(db: Session, user: User, coupon_code: str | None) -> Order:
    """장바구니 → 주문(PENDING_PAYMENT). 하나의 트랜잭션에서 재고를 예약한다."""
    # ① 사용자 행 잠금: 같은 사용자의 동시 주문 요청을 직렬화한다.
    #    (없으면 두 요청이 같은 장바구니를 읽고 주문 2건을 만든다)
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    cart = db.scalars(select(CartItem).where(CartItem.user_id == user.id).order_by(CartItem.product_id)).all()
    if not cart:
        raise AppError(400, "CART_EMPTY", "장바구니가 비어 있습니다")

    # ② 상품 행 잠금: id 오름차순으로 잠가 교착(deadlock)을 피한다.
    qty = {c.product_id: c.quantity for c in cart}
    #    populate_existing: 장바구니 조회 때 joined 로딩으로 이미 세션에 올라온 Product 객체를
    #    잠근 뒤의 최신 값으로 덮어쓴다. 없으면 잠그기 전의 오래된 stock으로 검사·차감해
    #    동시 주문에서 초과 판매가 났다 (2026-12-05 test_no_overselling_under_concurrent_orders).
    unsafe = faults.active("stock.unsafe_reservation")  # [취약 모드] 기본 꺼짐
    stmt = select(Product).where(Product.id.in_(qty)).order_by(Product.id).execution_options(populate_existing=True)
    products = db.scalars(stmt if unsafe else stmt.with_for_update()).all()
    by_id = {p.id: p for p in products}

    unavailable = [pid for pid in qty if pid not in by_id or not by_id[pid].is_active]
    if unavailable:
        raise AppError(409, "PRODUCT_UNAVAILABLE", "판매하지 않는 상품이 있습니다", {"product_ids": unavailable})
    shortages = [
        {"product_id": p.id, "name": p.name, "stock": p.stock, "requested": qty[p.id]}
        for p in products if p.stock < qty[p.id]
    ]
    if shortages:
        raise AppError(409, "OUT_OF_STOCK", "재고가 부족한 상품이 있습니다", shortages)

    items_amount = sum(p.price * qty[p.id] for p in products)
    coupon = check_coupon(db, user.id, coupon_code, items_amount, lock=True) if coupon_code else None
    discount = calc_discount(coupon, items_amount) if coupon else 0

    order = Order(
        order_no=_order_no(), user_id=user.id, coupon_id=coupon.id if coupon else None,
        status=PENDING_PAYMENT, items_amount=items_amount, discount_amount=discount,
        total_amount=items_amount - discount,
        expires_at=utcnow() + timedelta(seconds=settings.order_payment_ttl_seconds),
    )
    db.add(order)
    db.flush()

    if unsafe:
        time.sleep(unsafe["delay_ms"] / 1000)  # 검사와 차감 사이 경쟁 구간을 넓힌다
    for p in products:
        n = qty[p.id]
        # 이중 방어: 파이썬 값이 아니라 SQL에서 stock = stock - n 으로 차감하고, CHECK(stock >= 0)가 최후 방어선
        # 취약 모드는 잠금 없이 읽은 값으로 덮어써서 lost update(초과 판매)를 재현한다
        p.stock = (p.stock - n) if unsafe else (Product.stock - n)
        db.add(OrderItem(order_id=order.id, product_id=p.id, product_name=p.name, unit_price=p.price, quantity=n))
        db.add(StockMovement(product_id=p.id, order_id=order.id, delta=-n, reason="RESERVE"))

    if coupon:
        coupon.used_count = Coupon.used_count + 1
        db.add(CouponRedemption(user_id=user.id, coupon_id=coupon.id, order_id=order.id))
    db.add(OrderStatusHistory(order_id=order.id, from_status=None, to_status=PENDING_PAYMENT, reason="ORDER_CREATED"))
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError(409, "CONFLICT", "동시에 처리된 요청과 충돌했습니다. 다시 시도해 주세요")
    db.refresh(order)
    return order


def lock_order(db: Session, order_no: str, user_id: int | None = None) -> Order:
    stmt = (select(Order).where(Order.order_no == order_no)
            .with_for_update(of=Order).execution_options(populate_existing=True))
    order = db.scalar(stmt)
    # 남의 주문은 "없음"과 같은 응답 (IDOR 방지)
    if order is None or (user_id is not None and order.user_id != user_id):
        if order is not None:
            detected_attack("authz.foreign_resource", "authz.order_owner", blocked=True, user_id=user_id,
                            target_type="order", target_id=order.id)
        raise AppError(404, "NOT_FOUND", "주문을 찾을 수 없습니다")
    return order


def open_payment_window(db: Session, order_no: str, user_id: int) -> Order:
    """외부 결제창을 열기 직전 호출: 결제 기한을 지금+15분으로 늘린다(주문 생성+20분 상한).
    카드 인증을 마쳤는데 주문이 먼저 만료돼 결제가 실패하는 문제(2026-12-07 실결제 2회 실패) 방지.
    이미 만료된 주문은 살리지 않는다 — 만료 배치가 재고를 돌려줬을 수 있다."""
    order = lock_order(db, order_no, user_id)
    if order.status not in BEFORE_PAYMENT:
        raise AppError(409, "ORDER_NOT_PAYABLE", "결제할 수 없는 주문입니다", {"status": order.status})
    now = utcnow()
    if order.expires_at <= now:
        raise AppError(409, "ORDER_EXPIRED", "결제 기한이 지난 주문입니다")
    order.expires_at = extended_expiry(order.created_at, order.expires_at, now)
    db.commit()
    db.refresh(order)
    return order


def extended_expiry(created_at, expires_at, now):
    """결제창 연장 후 기한 = min(지금+15분, 생성+20분), 단 기존 기한보다 줄이지 않는다."""
    cap = created_at + timedelta(seconds=settings.payment_window_max_seconds)
    return max(expires_at, min(now + timedelta(seconds=settings.payment_window_seconds), cap))


def _release_stock(db: Session, order: Order) -> None:
    """이 주문이 아직 쥐고 있는 예약 재고(RESERVE - RELEASE)를 모두 돌려준다. 여러 번 불려도 안전."""
    rows = db.execute(
        select(StockMovement.product_id, func.sum(StockMovement.delta))
        .where(StockMovement.order_id == order.id, StockMovement.reason.in_(["RESERVE", "RELEASE"]))
        .group_by(StockMovement.product_id)
        .order_by(StockMovement.product_id)
    ).all()
    held = {pid: -total for pid, total in rows if total < 0}
    if not held:
        return
    products = db.scalars(select(Product).where(Product.id.in_(held)).order_by(Product.id)
                          .with_for_update().execution_options(populate_existing=True)).all()
    for p in products:
        p.stock = Product.stock + held[p.id]
        db.add(StockMovement(product_id=p.id, order_id=order.id, delta=held[p.id], reason="RELEASE"))


def _restore_coupon(db: Session, order: Order) -> None:
    if order.coupon_id is None:
        return
    removed = db.execute(delete(CouponRedemption).where(CouponRedemption.order_id == order.id)).rowcount
    if removed:
        coupon = db.scalar(select(Coupon).where(Coupon.id == order.coupon_id)
                           .with_for_update().execution_options(populate_existing=True))
        coupon.used_count = Coupon.used_count - 1


def transition(db: Session, order: Order, to: str, reason: str) -> Order:
    """상태 전이의 유일한 입구. 호출 전에 order 행이 잠겨 있어야 한다(lock_order)."""
    if to not in ALLOWED.get(order.status, set()):
        raise AppError(409, "INVALID_STATE_TRANSITION",
                       f"{order.status} 상태에서 {to}(으)로 바꿀 수 없습니다",
                       {"from": order.status, "to": to, "allowed": sorted(ALLOWED.get(order.status, set()))})
    before = order.status
    if to == CANCELLED:
        _release_stock(db, order)
        if before in BEFORE_PAYMENT:  # 결제 전 취소·만료만 쿠폰을 돌려준다 (CPN-05)
            _restore_coupon(db, order)
    order.status = to
    db.add(OrderStatusHistory(order_id=order.id, from_status=before, to_status=to, reason=reason))
    return order


def expire_overdue(db: Session) -> list[str]:
    """결제 기한이 지난 결제 전 주문을 CANCELLED로 바꾼다 (ORD-03).
    SKIP LOCKED: 사용자가 동시에 취소 중인 주문은 건너뛰고 다음 주기에 다시 본다."""
    overdue = db.scalars(
        select(Order).where(Order.status.in_(BEFORE_PAYMENT), Order.expires_at <= utcnow())
        .order_by(Order.id).with_for_update(skip_locked=True, of=Order)
        .execution_options(populate_existing=True)
    ).all()
    for o in overdue:
        transition(db, o, CANCELLED, "PAYMENT_EXPIRED")
    db.commit()
    return [o.order_no for o in overdue]


def integrity_report(db: Session) -> dict:
    """정합성 검사 (docs/03_ERD.md INT-01~06 + 04_STATE_MACHINE.md §3 상태 매핑)."""
    issues: list[dict] = []
    ledger = dict(db.execute(select(StockMovement.product_id, func.sum(StockMovement.delta))
                             .group_by(StockMovement.product_id)).all())
    for p in db.scalars(select(Product).order_by(Product.id)):
        if ledger.get(p.id, 0) != p.stock:
            issues.append({"rule": "INT-01", "product_id": p.id, "stock": p.stock, "ledger": ledger.get(p.id, 0)})

    held = defaultdict(int)
    for oid, total in db.execute(
        select(StockMovement.order_id, func.sum(StockMovement.delta))
        .where(StockMovement.order_id.is_not(None), StockMovement.reason.in_(["RESERVE", "RELEASE"]))
        .group_by(StockMovement.order_id)
    ).all():
        held[oid] = total
    for o in db.scalars(select(Order).order_by(Order.id)):
        calc = sum(i.unit_price * i.quantity for i in o.items)
        if calc != o.items_amount:
            issues.append({"rule": "INT-05", "order_no": o.order_no, "items_amount": o.items_amount, "calculated": calc})
        if o.status == CANCELLED and held[o.id] != 0:
            issues.append({"rule": "INT-06", "order_no": o.order_no, "held": -held[o.id]})

    cancels = dict(db.execute(select(PaymentCancel.payment_id, func.sum(PaymentCancel.amount))
                              .group_by(PaymentCancel.payment_id)).all())
    pays_by_order = defaultdict(list)
    for p in db.scalars(select(Payment).order_by(Payment.id)):
        pays_by_order[p.order_id].append(p)
        if p.cancelled_amount != cancels.get(p.id, 0) or p.cancelled_amount > p.amount:
            issues.append({"rule": "INT-03", "payment_key": p.payment_key, "cancelled_amount": p.cancelled_amount,
                           "cancels_sum": cancels.get(p.id, 0), "amount": p.amount})
    for o in db.scalars(select(Order).order_by(Order.id)):
        live = [p for p in pays_by_order[o.id] if p.status != "ABORTED"]
        if o.status in PAID_STATES and len([p for p in live if p.status in ("DONE", "PARTIAL_CANCELED")]) != 1:
            issues.append({"rule": "INT-02", "order_no": o.order_no, "status": o.status, "live_payments": len(live)})
        for p in live:
            if p.amount != o.total_amount:
                issues.append({"rule": "INT-04", "order_no": o.order_no, "total_amount": o.total_amount, "payment_amount": p.amount})
            if o.status not in EXPECTED_ORDER_STATUS[p.status]:
                issues.append({"rule": "STATE_MISMATCH", "order_no": o.order_no, "order_status": o.status, "payment_status": p.status})
    return {"ok": not issues, "issues": issues}


PAID_STATES = {PAID, PARTIALLY_CANCELLED, PREPARING, SHIPPED, DELIVERED}
# 결제 상태 → 허용되는 주문 상태 (docs/04_STATE_MACHINE.md §3)
EXPECTED_ORDER_STATUS = {
    "DONE": {PAID, PREPARING, SHIPPED, DELIVERED},
    "PARTIAL_CANCELED": {PARTIALLY_CANCELLED, PREPARING, SHIPPED, DELIVERED},
    "CANCELED": {CANCELLED},
}
