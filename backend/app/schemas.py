import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=64)

    @field_validator("password")
    @classmethod
    def password_rule(cls, v: str) -> str:
        # AUTH-02: 영문 1자 이상 + 숫자 1자 이상
        if not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
            raise ValueError("비밀번호는 영문과 숫자를 각각 1자 이상 포함해야 합니다")
        return v


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=64)


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    role: str
    created_at: datetime


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    category: str
    price: int
    stock: int


class ProductPage(BaseModel):
    items: list[ProductOut]
    page: int
    size: int
    total: int


class CartAddIn(BaseModel):
    product_id: int = Field(ge=1)
    quantity: int = Field(ge=1, le=99)


class CartUpdateIn(BaseModel):
    quantity: int = Field(ge=1, le=99)


class CartItemOut(BaseModel):
    id: int
    product_id: int
    name: str
    unit_price: int
    quantity: int
    stock: int
    subtotal: int


class CartOut(BaseModel):
    items: list[CartItemOut]
    total_quantity: int
    total_amount: int


# ───────────── 2단계 ─────────────

class CouponValidateIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)


class CouponQuoteOut(BaseModel):
    code: str
    name: str
    items_amount: int
    discount_amount: int
    total_amount: int


class OrderCreateIn(BaseModel):
    # 쿠폰은 한 장만 받는다(문자열 1개). 배열을 보내면 422 → 중복 적용이 구조적으로 불가능.
    coupon_code: str | None = Field(None, min_length=1, max_length=40)


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    product_id: int
    product_name: str
    unit_price: int
    quantity: int


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    order_no: str
    status: str
    items_amount: int
    discount_amount: int
    total_amount: int
    coupon_code: str | None = None
    expires_at: datetime
    created_at: datetime
    items: list[OrderItemOut]


class StatusHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    from_status: str | None
    to_status: str
    reason: str
    created_at: datetime


class OrderDetailOut(OrderOut):
    history: list[StatusHistoryOut] = []
    payments: list["PaymentOut"] = []


class StatusChangeIn(BaseModel):
    status: str = Field(max_length=30)
    reason: str = Field("MANUAL", max_length=100)


class StockAdjustIn(BaseModel):
    delta: int = Field(ge=-100000, le=100000)
    memo: str = Field(max_length=200)

    @field_validator("delta")
    @classmethod
    def not_zero(cls, v: int) -> int:
        if v == 0:
            raise ValueError("delta는 0일 수 없습니다")
        return v


# ───────────── 3단계 ─────────────

class MockCheckoutIn(BaseModel):
    order_no: str = Field(max_length=64)
    amount: int = Field(ge=1)
    scenario: Literal["SUCCESS", "REJECT_CARD_PAYMENT", "INSUFFICIENT_BALANCE"] = "SUCCESS"


class PaymentConfirmIn(BaseModel):
    """토스 successUrl로 돌아온 값(paymentKey, orderId, amount)을 그대로 넘긴다."""
    payment_key: str = Field(min_length=1, max_length=200)
    order_no: str = Field(min_length=1, max_length=64)
    amount: int = Field(ge=1)


class PaymentCancelIn(BaseModel):
    cancel_amount: int | None = Field(None, ge=1)  # 없으면 남은 금액 전체 취소
    reason: str = Field(min_length=1, max_length=200)


class PaymentCancelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    amount: int
    reason: str  # 사용자 입력 그대로 (출력 이스케이프는 화면 책임, SEC-02)
    created_at: datetime


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    payment_key: str
    provider: str
    status: str
    amount: int
    cancelled_amount: int
    balance: int
    method: str | None
    failure_code: str | None
    approved_at: datetime | None
    cancels: list[PaymentCancelOut] = []


OrderDetailOut.model_rebuild()
