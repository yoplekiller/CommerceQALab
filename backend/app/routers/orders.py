from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import faults
from ..db import get_db
from ..errors import AppError
from ..models import CartItem, Order, OrderStatusHistory, Payment, User
from ..schemas import CouponQuoteOut, CouponValidateIn, OrderCreateIn, OrderDetailOut, OrderOut
from ..security import get_current_user
from ..security_events import detected_attack
from ..services import orders as svc
from ..services.coupons import calc_discount, check_coupon

router = APIRouter(tags=["orders"])


def order_out(order: Order, db: Session | None = None, detail: bool = False):
    data = OrderOut.model_validate(order).model_dump()
    data["coupon_code"] = order.coupon.code if order.coupon else None
    if not detail:
        return OrderOut(**data)
    history = db.scalars(select(OrderStatusHistory).where(OrderStatusHistory.order_id == order.id)
                         .order_by(OrderStatusHistory.id)).all()
    payments = db.scalars(select(Payment).where(Payment.order_id == order.id).order_by(Payment.id)).all()
    return OrderDetailOut(**data, history=history, payments=payments)


@router.post("/api/coupons/validate", response_model=CouponQuoteOut)
def validate_coupon(body: CouponValidateIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """현재 장바구니 기준 할인액 미리보기 (사용 처리는 하지 않음)."""
    cart = db.scalars(select(CartItem).where(CartItem.user_id == user.id)).all()
    items_amount = sum(c.product.price * c.quantity for c in cart)
    coupon = check_coupon(db, user.id, body.code, items_amount)
    discount = calc_discount(coupon, items_amount)
    return CouponQuoteOut(code=coupon.code, name=coupon.name, items_amount=items_amount,
                          discount_amount=discount, total_amount=items_amount - discount)


@router.post("/api/orders", response_model=OrderOut, status_code=201)
def create_order(body: OrderCreateIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return order_out(svc.create_order(db, user, body.coupon_code))


@router.get("/api/orders", response_model=list[OrderOut])
def my_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.id.desc())).all()
    return [order_out(o) for o in rows]


@router.get("/api/orders/{order_no}", response_model=OrderDetailOut)
def my_order(order_no: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    cond = [Order.order_no == order_no]
    if not faults.enabled("vuln.idor_orders"):  # [취약 모드 SEC-06] 켜면 주인 확인을 건너뜀
        cond.append(Order.user_id == user.id)
    order = db.scalar(select(Order).where(*cond))
    # 없는 주문과 남의 주문을 구분해 기록한다. 응답 시간으로 존재 여부가 드러나지 않게 조회는 항상 한다
    owner = db.execute(select(Order.id, Order.user_id).where(Order.order_no == order_no)).first()
    if owner and owner.user_id != user.id:
        detected_attack("authz.foreign_resource", "authz.order_owner", blocked=order is None, user_id=user.id,
                        target_type="order", target_id=owner.id)
    if order is None:
        raise AppError(404, "NOT_FOUND", "주문을 찾을 수 없습니다")
    return order_out(order, db, detail=True)


@router.post("/api/orders/{order_no}/payment-window", response_model=OrderOut)
def open_payment_window(order_no: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """외부 결제창(토스)을 열기 직전 호출 → 결제 기한 연장 (지금+15분, 주문 생성+20분 상한). ORD-05."""
    return order_out(svc.open_payment_window(db, order_no, user.id))


@router.post("/api/orders/{order_no}/cancel", response_model=OrderDetailOut)
def cancel_order(order_no: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """사용자 취소: 결제 전(PENDING_PAYMENT/PAYMENT_FAILED)만 가능. 결제 후 취소는 3단계(환불)."""
    order = svc.lock_order(db, order_no, user.id)
    if order.status not in svc.BEFORE_PAYMENT:
        raise AppError(409, "INVALID_STATE_TRANSITION", "결제 전 주문만 직접 취소할 수 있습니다",
                       {"from": order.status, "to": svc.CANCELLED})
    svc.transition(db, order, svc.CANCELLED, "USER_CANCELLED")
    db.commit()
    return order_out(order, db, detail=True)
