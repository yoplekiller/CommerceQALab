"""QA 데이터 셋업 API (QA-08, 7단계) — 외부 QA 도구(CommerceQAToolkit target)가 설정 파일만으로 붙을 수 있게 하는 입구.

원칙: **지름길을 만들지 않는다.** 주문은 실제 서비스 함수(장바구니 → create_order → Mock PG 승인 → confirm_payment)를
그대로 거쳐 만든다. 그래서 재고 예약·원장·쿠폰·결제·장애 주입이 고객 흐름과 똑같이 적용되고, 만든 데이터도
정합성 검사(INT-01~06)를 통과해야 한다. 상태를 규칙 없이 바꾸는 건 기존 force-status 하나뿐이다.

- 인증: 회원별 JWT 대신 `X-QA-Token` (외부 도구는 고정 헤더만 다룰 수 있다)
- 운영(APP_ENV=production)에서는 라우터 자체가 등록되지 않는다 (main.py, QA-02)
"""
import re
import secrets
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..errors import AppError
from ..models import CartItem, Coupon, Order, Payment, Product, StockMovement, User, utcnow
from ..payments import mock_pg
from ..payments.gateway import gateway_for_key
from ..schemas import OrderDetailOut
from ..security import hash_password
from ..services import orders as svc
from ..services.payments import cancel_payment, confirm_payment
from .cart import MAX_QTY
from .orders import order_out
from .qa import require_qa_token

router = APIRouter(prefix="/api/qa", tags=["qa-setup"], dependencies=[Depends(require_qa_token)])

# 공개 가입(EmailStr)은 .local 같은 특수 도메인을 거부한다. QA 도구는 `qa+xxx@test.local` 처럼
# 실제로 존재할 수 없는 주소를 일부러 쓰므로 형식만 본다. 이렇게 만든 회원은 화면 로그인용이 아니다.
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
# 로컬 QA 전용 고정값(시드 계정과 같은 수준). production에선 이 라우터를 등록하지 않고(main.py) QA 토큰도 필수라 B105 예외 처리
QA_USER_PASSWORD = "QaUser1234"  # nosec B105


class QaUserIn(BaseModel):
    email: str = Field(max_length=254)
    name: str | None = Field(None, max_length=100)  # 이 서비스엔 이름 칸이 없다. 받기만 하고 쓰지 않는다

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL.match(v):
            raise ValueError("이메일 형식이 아닙니다")
        return v


class QaCouponIn(BaseModel):
    discount_type: Literal["FIXED", "PERCENT"]
    value: int = Field(gt=0, le=10_000_000)
    max_discount: int | None = Field(None, gt=0)
    min_order_amount: int = Field(0, ge=0)
    expires_in_days: int = Field(30, ge=1, le=365)
    user_id: int | None = None  # 이 서비스의 쿠폰은 회원에 묶이지 않는다 (코드 기반). 받기만 한다

    @field_validator("value")
    @classmethod
    def _percent(cls, v: int, info) -> int:
        if info.data.get("discount_type") == "PERCENT" and v > 100:
            raise ValueError("정률 할인은 100% 이하")
        return v


class QaOrderItemIn(BaseModel):
    product_id: int
    quantity: int = Field(ge=1, le=MAX_QTY)


class QaOrderIn(BaseModel):
    user_id: int
    items: list[QaOrderItemIn] = Field(min_length=1, max_length=20)
    coupon_code: str | None = Field(None, max_length=40)
    pay: bool = True  # False면 PENDING_PAYMENT에서 멈춘다 (결제 만료·재시도 시나리오용)
    pay_scenario: Literal["SUCCESS", "REJECT_CARD_PAYMENT", "INSUFFICIENT_BALANCE"] = "SUCCESS"


class QaStockIn(BaseModel):
    stock: int = Field(ge=0, le=1_000_000)


class QaRefundIn(BaseModel):
    reason: str = Field("QA 도구 전체 취소", max_length=200)


@router.post("/users", status_code=201)
def qa_create_user(body: QaUserIn, db: Session = Depends(get_db)):
    user = User(email=body.email, password_hash=hash_password(QA_USER_PASSWORD), role="customer")
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError(409, "EMAIL_TAKEN", "이미 가입된 이메일입니다")
    return {"id": user.id, "email": user.email, "role": user.role}


@router.post("/coupons", status_code=201)
def qa_issue_coupon(body: QaCouponIn, db: Session = Depends(get_db)):
    """1회용 쿠폰 발급. 실제 쿠폰 테이블에 넣으므로 주문할 때 CPN-01~05 규칙이 그대로 적용된다."""
    coupon = Coupon(
        code=f"QA-{secrets.token_hex(4).upper()}", name=f"QA 도구 {body.discount_type} {body.value}",
        type=body.discount_type, value=body.value,
        max_discount=body.max_discount if body.discount_type == "PERCENT" else None,
        min_order_amount=body.min_order_amount, usage_limit=1,
        expires_at=utcnow() + timedelta(days=body.expires_in_days),
    )
    db.add(coupon)
    db.commit()
    return {"id": coupon.id, "code": coupon.code, "type": coupon.type, "value": coupon.value,
            "max_discount": coupon.max_discount, "usage_limit": coupon.usage_limit}


def _user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise AppError(404, "NOT_FOUND", "회원을 찾을 수 없습니다")
    return user


@router.post("/orders", response_model=OrderDetailOut, status_code=201)
def qa_create_order(body: QaOrderIn, db: Session = Depends(get_db)):
    """주문 자동 생성: 그 회원의 장바구니를 items로 **덮어쓰고** 실제 주문 생성 → (pay면) Mock PG 결제까지.

    결제가 거절·장애로 실패하면 그 오류를 그대로 돌려준다 (주문은 PAYMENT_FAILED 등으로 남는다).
    """
    user = _user(db, body.user_id)
    qty: dict[int, int] = {}
    for it in body.items:  # 같은 상품이 두 줄이면 합산 (CART-02와 같은 규칙)
        qty[it.product_id] = qty.get(it.product_id, 0) + it.quantity
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(qty)))}
    for pid, n in qty.items():
        p = products.get(pid)
        if p is None or not p.is_active:
            raise AppError(404, "NOT_FOUND", "상품을 찾을 수 없습니다", {"product_id": pid})
        if n > MAX_QTY:
            raise AppError(400, "QUANTITY_LIMIT", f"한 상품은 최대 {MAX_QTY}개까지 담을 수 있습니다", {"product_id": pid})
    # 재고 검사는 create_order가 행 잠금 아래에서 한다 (여기서 먼저 보면 경쟁 상태에서 의미가 없다)
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    for pid, n in qty.items():
        db.add(CartItem(user_id=user.id, product_id=pid, quantity=n))
    db.commit()

    order = svc.create_order(db, user, body.coupon_code)
    if body.pay:
        key = mock_pg.checkout(order.order_no, order.total_amount, body.pay_scenario)["payment_key"]
        confirm_payment(db, gateway_for_key(key), user, key, order.order_no, order.total_amount)
    db.expire_all()
    return order_out(db.scalar(select(Order).where(Order.id == order.id)), db, detail=True)


@router.get("/orders/{order_no}", response_model=OrderDetailOut)
def qa_get_order(order_no: str, db: Session = Depends(get_db)):
    order = db.scalar(select(Order).where(Order.order_no == order_no))
    if order is None:
        raise AppError(404, "NOT_FOUND", "주문을 찾을 수 없습니다")
    return order_out(order, db, detail=True)


@router.post("/orders/{order_no}/refund", response_model=OrderDetailOut)
def qa_refund_order(order_no: str, body: QaRefundIn, db: Session = Depends(get_db)):
    """결제된 주문 전체 취소 = 실제 환불 흐름(cancel_payment: PG 취소 → 결제 CANCELED → 주문 CANCELLED → 재고 복구).
    qa/transition으로 PAID → CANCELLED를 하면 결제는 DONE으로 남아 STATE_MISMATCH가 되므로 이 경로를 쓴다."""
    order = db.scalar(select(Order).where(Order.order_no == order_no))
    if order is None:
        raise AppError(404, "NOT_FOUND", "주문을 찾을 수 없습니다")
    live = db.scalar(select(Payment).where(Payment.order_id == order.id,
                                           Payment.status.in_(("DONE", "PARTIAL_CANCELED"))).order_by(Payment.id))
    if live is None:
        raise AppError(409, "NOT_CANCELLABLE", "환불할 결제가 없습니다", {"order_status": order.status})
    # 주문 주인 자격으로 취소 (cancel_payment의 주인/관리자 검사를 그대로 통과시킨다)
    cancel_payment(db, gateway_for_key(live.payment_key), db.get(User, order.user_id), live.payment_key, None, body.reason)
    db.expire_all()
    return order_out(db.scalar(select(Order).where(Order.id == order.id)), db, detail=True)


@router.put("/products/{product_id}/stock")
def qa_set_stock(product_id: int, body: QaStockIn, db: Session = Depends(get_db)):
    """재고를 절대값으로 맞춘다 (품절 만들기 등). 차이만큼 원장에 ADJUST로 남겨 INT-01(재고 = 원장 합계)을 지킨다."""
    product = db.scalar(select(Product).where(Product.id == product_id)
                        .with_for_update().execution_options(populate_existing=True))
    if product is None:
        raise AppError(404, "NOT_FOUND", "상품을 찾을 수 없습니다")
    delta = body.stock - product.stock
    if delta:
        product.stock = Product.stock + delta
        db.add(StockMovement(product_id=product.id, delta=delta, reason="ADJUST", memo="QA 도구 재고 설정"))
    db.commit()
    db.refresh(product)
    return {"id": product.id, "stock": product.stock, "delta": delta}
