"""QA 전용 API. APP_ENV=production이면 라우터 자체를 등록하지 않는다(main.py) + 토큰 검사."""
import hmac

from fastapi import APIRouter, Depends, Header
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..errors import AppError
from ..models import CartItem, Product, User
from ..seed import reset_and_seed


def require_qa_token(x_qa_token: str | None = Header(None)) -> None:
    if not x_qa_token or not hmac.compare_digest(x_qa_token, settings.qa_token):
        raise AppError(403, "FORBIDDEN", "QA 토큰이 올바르지 않습니다")


router = APIRouter(prefix="/api/qa", tags=["qa"], dependencies=[Depends(require_qa_token)])


@router.post("/reset")
def reset():
    return reset_and_seed()


@router.get("/status")
def status(db: Session = Depends(get_db)):
    return {
        "env": settings.app_env,
        "counts": {
            "users": db.scalar(select(func.count()).select_from(User)),
            "products": db.scalar(select(func.count()).select_from(Product)),
            "cart_items": db.scalar(select(func.count()).select_from(CartItem)),
        },
    }
