from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .errors import AppError
from .models import User

ALGORITHM = "HS256"
_bearer = HTTPBearer(auto_error=False)


def hash_password(raw: str) -> str:
    return bcrypt.hashpw(raw.encode(), bcrypt.gensalt()).decode()


def verify_password(raw: str, hashed: str) -> bool:
    return bcrypt.checkpw(raw.encode(), hashed.encode())


# 존재하지 않는 계정에도 같은 비용으로 비교해, 응답 시간으로 계정 존재 여부가 드러나지 않게 한다.
DUMMY_HASH = hash_password("dummy-password-0")


def create_access_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def _unauthorized(msg: str = "인증이 필요합니다") -> AppError:
    return AppError(401, "UNAUTHORIZED", msg)


def get_current_user(
    cred: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if cred is None:
        raise _unauthorized()
    try:
        # algorithms를 고정해 'alg: none' 같은 알고리즘 바꿔치기를 막는다.
        payload = jwt.decode(cred.credentials, settings.jwt_secret, algorithms=[ALGORITHM])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise _unauthorized("유효하지 않거나 만료된 토큰입니다")
    user = db.get(User, user_id)
    if user is None:
        raise _unauthorized("유효하지 않거나 만료된 토큰입니다")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise AppError(403, "FORBIDDEN", "관리자 권한이 필요합니다")
    return user
