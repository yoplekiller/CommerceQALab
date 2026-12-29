from fastapi import APIRouter, Depends
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..errors import AppError
from ..models import CartItem, Product, User
from ..schemas import CartAddIn, CartItemOut, CartOut, CartUpdateIn
from ..security import get_current_user
from ..security_events import detected_attack

router = APIRouter(prefix="/api/cart", tags=["cart"])
MAX_QTY = 99


def _cart(db: Session, user: User) -> CartOut:
    rows = db.scalars(
        select(CartItem).where(CartItem.user_id == user.id).order_by(CartItem.id)
    ).all()
    # CART-04: 금액은 항상 현재 상품 가격으로 서버가 계산
    items = [
        CartItemOut(
            id=r.id,
            product_id=r.product_id,
            name=r.product.name,
            unit_price=r.product.price,
            quantity=r.quantity,
            stock=r.product.stock,
            subtotal=r.product.price * r.quantity,
        )
        for r in rows
    ]
    return CartOut(
        items=items,
        total_quantity=sum(i.quantity for i in items),
        total_amount=sum(i.subtotal for i in items),
    )


def _check_quantity(product: Product, quantity: int) -> None:
    if quantity > MAX_QTY:
        raise AppError(400, "QUANTITY_LIMIT", f"한 상품은 최대 {MAX_QTY}개까지 담을 수 있습니다")
    if quantity > product.stock:
        raise AppError(
            409, "OUT_OF_STOCK", "재고가 부족합니다",
            {"product_id": product.id, "stock": product.stock, "requested": quantity},
        )


def _own_item(db: Session, user: User, item_id: int) -> CartItem:
    item = db.get(CartItem, item_id)
    # CART-01/SEC-03: 남의 항목도 "없음"으로 응답해 존재 여부를 숨긴다
    if item is None or item.user_id != user.id:
        if item is not None:
            detected_attack("authz.foreign_resource", "authz.cart_owner", blocked=True, user_id=user.id,
                            target_type="cart_item", target_id=item.id)
        raise AppError(404, "NOT_FOUND", "장바구니 항목을 찾을 수 없습니다")
    return item


@router.get("", response_model=CartOut)
def get_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _cart(db, user)


@router.post("/items", response_model=CartOut, status_code=201)
def add_item(body: CartAddIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    product = db.get(Product, body.product_id)
    if product is None or not product.is_active:
        raise AppError(404, "NOT_FOUND", "상품을 찾을 수 없습니다")
    item = db.scalar(
        select(CartItem).where(CartItem.user_id == user.id, CartItem.product_id == product.id)
    )
    new_qty = body.quantity + (item.quantity if item else 0)  # CART-02: 같은 상품은 합산
    _check_quantity(product, new_qty)
    if item:
        item.quantity = new_qty
    else:
        db.add(CartItem(user_id=user.id, product_id=product.id, quantity=new_qty))
    db.commit()
    return _cart(db, user)


@router.patch("/items/{item_id}", response_model=CartOut)
def update_item(
    item_id: int, body: CartUpdateIn,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    item = _own_item(db, user, item_id)
    _check_quantity(item.product, body.quantity)
    item.quantity = body.quantity
    db.commit()
    return _cart(db, user)


@router.delete("/items/{item_id}", response_model=CartOut)
def remove_item(item_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.delete(_own_item(db, user, item_id))
    db.commit()
    return _cart(db, user)


@router.delete("", response_model=CartOut)
def clear_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    db.commit()
    return _cart(db, user)
