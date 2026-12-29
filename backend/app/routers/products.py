from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .. import faults
from ..db import get_db
from ..detection import sqli_rule
from ..errors import AppError
from ..models import Product
from ..schemas import ProductOut, ProductPage
from ..security_events import detected_attack

router = APIRouter(prefix="/api/products", tags=["products"])

# SEC-01: 정렬은 사용자 입력을 SQL에 넣지 않고, 미리 정한 컬럼 조합에서만 고른다.
SORTS = {
    "newest": (Product.created_at.desc(), Product.id.desc()),
    "price_asc": (Product.price.asc(), Product.id.asc()),
    "price_desc": (Product.price.desc(), Product.id.asc()),
    "name": (Product.name.asc(), Product.id.asc()),
}
SortKey = Literal["newest", "price_asc", "price_desc", "name"]


def _escape_like(text: str) -> str:
    # 검색어의 % _ \ 를 문자 그대로 찾도록 이스케이프 ("100%" 검색이 전체 매칭되지 않게)
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("", response_model=ProductPage)
def list_products(
    q: str | None = Query(None, max_length=100),
    category: str | None = Query(None, max_length=50),
    min_price: int | None = Query(None, ge=0),
    max_price: int | None = Query(None, ge=0),
    in_stock: bool = False,
    sort: SortKey = "newest",
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    if min_price is not None and max_price is not None and min_price > max_price:
        raise AppError(422, "VALIDATION_ERROR", "min_price는 max_price보다 클 수 없습니다")

    # SQL을 실행하기 전에 남긴다(오류로 끝나도 기록되게). 요청을 거부하지 않으므로 방어가 켜져 있어도 not_blocked이고,
    # 실제로 데이터가 샜는지는 응답 내용을 본 쪽이 판정한다.
    for field, value in (("search", q), ("category", category)):
        if rule := sqli_rule(value):
            detected_attack("sqli.suspected", rule, blocked=False, target_type=field)

    if q and faults.enabled("vuln.sqli_search"):
        # [취약 모드 SEC-06] 데모 전용: 입력을 SQL 문자열에 그대로 이어붙인다. 기본 꺼짐, 운영에서는 동작 안 함.
        sql = ("SELECT id, name, category, price, stock FROM products "  # nosec B608 - 의도적 취약 모드
               f"WHERE is_active = true AND name ILIKE '%{q}%' ORDER BY id")
        rows = [dict(r._mapping) for r in db.execute(text(sql))]
        return ProductPage(items=rows, page=1, size=max(len(rows), 1), total=len(rows))

    cond = [Product.is_active.is_(True)]
    if q and q.strip():
        cond.append(Product.name.ilike(f"%{_escape_like(q.strip())}%", escape="\\"))
    if category:
        cond.append(Product.category == category)
    if min_price is not None:
        cond.append(Product.price >= min_price)
    if max_price is not None:
        cond.append(Product.price <= max_price)
    if in_stock:
        cond.append(Product.stock > 0)

    total = db.scalar(select(func.count()).select_from(Product).where(*cond))
    rows = db.scalars(
        select(Product).where(*cond).order_by(*SORTS[sort]).offset((page - 1) * size).limit(size)
    ).all()
    return ProductPage(items=rows, page=page, size=size, total=total)


@router.get("/categories", response_model=list[str])
def categories(db: Session = Depends(get_db)):
    stmt = select(Product.category).where(Product.is_active.is_(True)).distinct().order_by(Product.category)
    return db.scalars(stmt).all()


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: Session = Depends(get_db)):
    p = db.get(Product, product_id)
    if p is None or not p.is_active:
        raise AppError(404, "NOT_FOUND", "상품을 찾을 수 없습니다")
    return p
