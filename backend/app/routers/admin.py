from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..errors import AppError
from ..models import Order, Product, StockMovement, User
from ..schemas import OrderDetailOut, OrderOut, ProductOut, StatusChangeIn, StockAdjustIn, UserOut
from ..security import require_admin
from ..services import orders as svc
from .orders import order_out

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])

# 관리자가 직접 바꿀 수 있는 상태는 배송 단계뿐. 결제 관련 상태는 결제 흐름(3단계)만 바꾼다.
ADMIN_SETTABLE = {svc.PREPARING, svc.SHIPPED, svc.DELIVERED}


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db)):
    return db.scalars(select(User).order_by(User.id)).all()


@router.get("/orders", response_model=list[OrderOut])
def list_orders(status: str | None = Query(None, max_length=30), db: Session = Depends(get_db)):
    stmt = select(Order).order_by(Order.id.desc())
    if status:
        stmt = stmt.where(Order.status == status)
    return [order_out(o) for o in db.scalars(stmt).all()]


@router.patch("/orders/{order_no}/status", response_model=OrderDetailOut)
def change_status(order_no: str, body: StatusChangeIn, db: Session = Depends(get_db)):
    if body.status not in ADMIN_SETTABLE:
        raise AppError(400, "STATUS_NOT_ALLOWED_FOR_ADMIN",
                       f"관리자는 {sorted(ADMIN_SETTABLE)} 상태로만 변경할 수 있습니다")
    order = svc.lock_order(db, order_no)
    svc.transition(db, order, body.status, f"ADMIN:{body.reason}")
    db.commit()
    return order_out(order, db, detail=True)


@router.patch("/products/{product_id}/stock", response_model=ProductOut)
def adjust_stock(product_id: int, body: StockAdjustIn, db: Session = Depends(get_db)):
    product = db.scalar(select(Product).where(Product.id == product_id)
                        .with_for_update().execution_options(populate_existing=True))
    if product is None:
        raise AppError(404, "NOT_FOUND", "상품을 찾을 수 없습니다")
    if product.stock + body.delta < 0:
        raise AppError(409, "NEGATIVE_STOCK", "재고는 0보다 작아질 수 없습니다",
                       {"stock": product.stock, "delta": body.delta})
    product.stock = Product.stock + body.delta
    db.add(StockMovement(product_id=product.id, delta=body.delta, reason="ADJUST", memo=body.memo))
    db.commit()
    db.refresh(product)
    return product
