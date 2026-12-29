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
from .security_events import audit, detected_attack

ALGORITHM = "HS256"
# 서버 간·VM 시계 오차 허용. 없으면 시계가 뒤로 보정되는 순간 방금 발급한 토큰의 iat가 '미래'가 되어
# ImmatureSignatureError(401)가 난다 — Docker Desktop에서 실제로 간헐 401 발생 (2026-12-05)
CLOCK_SKEW_LEEWAY_SECONDS = 30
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
        "role": user.role,  # 참고용. 권한 판단은 항상 DB의 role로 한다
        "ver": user.token_version,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def _unauthorized(msg: str = "인증이 필요합니다") -> AppError:
    return AppError(401, "UNAUTHORIZED", msg)


def _token_rejected(exc: Exception) -> None:
    """만료·형식 오류는 평소에도 생긴다 → 감사 기록. 서명·알고리즘이 다르면 서버가 발급하지 않은 토큰이다 → 위조 의심."""
    if isinstance(exc, (jwt.InvalidSignatureError, jwt.InvalidAlgorithmError)):
        reason = "bad_signature" if isinstance(exc, jwt.InvalidSignatureError) else "bad_algorithm"
        detected_attack("auth.token_forged", "auth.token_signature", blocked=True, reason=reason)
    else:
        audit("auth.token_rejected", block="blocked", reason="expired" if isinstance(exc, jwt.ExpiredSignatureError) else "malformed")


def get_current_user(
    cred: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if cred is None:
        audit("auth.token_rejected", block="blocked", reason="missing")
        raise _unauthorized()
    try:
        # algorithms를 고정해 'alg: none' 같은 알고리즘 바꿔치기를 막는다.
        payload = jwt.decode(cred.credentials, settings.jwt_secret, algorithms=[ALGORITHM],
                             leeway=CLOCK_SKEW_LEEWAY_SECONDS)
        user_id = int(payload["sub"])
        ver = int(payload["ver"])
    except (jwt.PyJWTError, KeyError, ValueError) as e:
        _token_rejected(e)
        raise _unauthorized("유효하지 않거나 만료된 토큰입니다")
    user = db.get(User, user_id)
    if user is None or user.token_version != ver:  # 로그아웃으로 폐기된 토큰
        audit("auth.token_rejected", block="blocked", reason="revoked", user_id=user_id if user else None)
        raise _unauthorized("유효하지 않거나 만료된 토큰입니다")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        detected_attack("authz.admin_denied", "authz.admin_role", blocked=True, user_id=user.id)
        raise AppError(403, "FORBIDDEN", "관리자 권한이 필요합니다")
    return user
