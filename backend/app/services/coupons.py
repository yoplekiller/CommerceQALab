"""쿠폰 규칙 (CPN-01~05). 주문 1건에 쿠폰 1장, 사용자당 같은 쿠폰 1회."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import AppError
from ..models import Coupon, CouponRedemption, utcnow


def calc_discount(coupon: Coupon, items_amount: int) -> int:
    if coupon.type == "FIXED":
        discount = coupon.value
    else:  # PERCENT: 원 단위 절사
        discount = items_amount * coupon.value // 100
        if coupon.max_discount is not None:
            discount = min(discount, coupon.max_discount)
    return min(discount, items_amount)  # 할인액은 상품 금액을 넘지 않는다


def check_coupon(db: Session, user_id: int, code: str, items_amount: int, *, lock: bool = False) -> Coupon:
    """사용 가능 여부를 검사한다. lock=True면 쿠폰 행을 잠근다(주문 생성 시 사용 횟수 경쟁 방지)."""
    stmt = select(Coupon).where(Coupon.code == code.strip().upper())
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    coupon = db.scalar(stmt)
    if coupon is None or not coupon.is_active:
        raise AppError(404, "COUPON_NOT_FOUND", "사용할 수 없는 쿠폰입니다")
    if coupon.expires_at is not None and coupon.expires_at <= utcnow():
        raise AppError(400, "COUPON_EXPIRED", "만료된 쿠폰입니다")
    if items_amount < coupon.min_order_amount:
        raise AppError(400, "COUPON_MIN_ORDER_NOT_MET",
                       f"{coupon.min_order_amount:,}원 이상 주문 시 사용할 수 있습니다",
                       {"min_order_amount": coupon.min_order_amount, "items_amount": items_amount})
    used = db.scalar(select(CouponRedemption.id).where(
        CouponRedemption.user_id == user_id, CouponRedemption.coupon_id == coupon.id))
    if used:
        raise AppError(409, "COUPON_ALREADY_USED", "이미 사용한 쿠폰입니다")
    if coupon.usage_limit is not None and coupon.used_count >= coupon.usage_limit:
        raise AppError(409, "COUPON_EXHAUSTED", "선착순 수량이 모두 소진된 쿠폰입니다")
    return coupon
