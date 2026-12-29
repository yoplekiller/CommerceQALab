from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import faults
from ..config import settings
from ..db import get_db
from ..detection import login_failures
from ..errors import AppError
from ..log_safety import account_ref
from ..models import LoginAttempt, User
from ..schemas import LoginIn, RegisterIn, TokenOut, UserOut
from ..security_events import audit, detected_attack
from ..security import DUMMY_HASH, create_access_token, get_current_user, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise AppError(409, "EMAIL_TAKEN", "이미 가입된 이메일입니다")
    user = User(email=email, password_hash=hash_password(body.password), role="customer")
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # 동시에 같은 이메일로 가입한 경우
        db.rollback()
        raise AppError(409, "EMAIL_TAKEN", "이미 가입된 이메일입니다")
    return user


def _record_login_failure(email: str) -> None:
    """실패 1건은 감사 기록, 60초 안에 5회가 되면 무차별 대입 의심 1건. 계정이 있는지는 남기지 않는다."""
    ref = account_ref(email)
    audit("auth.login_failed", reason="bad_credentials", account_ref=ref)
    if login_failures.add(ref):
        # 이 요청은 비밀번호 확인까지 진행됐다 → not_blocked. 이후의 차단은 auth.login_blocked로 따로 남는다
        detected_attack("auth.bruteforce_suspected", "auth.login_failures_60s", blocked=False, account_ref=ref,
                        context={"attempt_count": login_failures.threshold, "window_seconds": login_failures.window_seconds})


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    email = body.email.lower()
    now = datetime.now(timezone.utc)
    attempt = None
    if not faults.enabled("vuln.no_login_lockout"):  # [취약 모드] 켜면 무차별 대입이 무제한
        # AUTH-06: 이메일별 행을 잠가 같은 계정의 로그인을 직렬화한다.
        # 잠그지 않으면 동시에 20번 시도할 때 전부 '잠금 전' 상태를 읽어 5회 제한을 넘는다.
        db.execute(pg_insert(LoginAttempt).values(email=email, failed_count=0).on_conflict_do_nothing())
        attempt = db.scalar(select(LoginAttempt).where(LoginAttempt.email == email)
                            .with_for_update().execution_options(populate_existing=True))
        if attempt.locked_until and attempt.locked_until > now:
            db.rollback()
            # 비밀번호를 확인하지 않았으므로 실패 횟수(60초 집계)에는 넣지 않는다. 진짜 주인일 수도 있어 의도는 '모름'
            detected_attack("auth.login_blocked", "auth.account_locked", blocked=True, attempt="unknown",
                            account_ref=account_ref(email))
            raise AppError(429, "ACCOUNT_LOCKED", "로그인 시도가 너무 많습니다. 잠시 후 다시 시도하세요",
                           {"retry_after_seconds": int((attempt.locked_until - now).total_seconds()) + 1})
        if attempt.locked_until:  # 잠금 시간이 지났으면 새로 센다
            attempt.locked_until, attempt.failed_count = None, 0

    user = db.scalar(select(User).where(User.email == email))
    ok = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    if not user or not ok:
        if attempt:
            attempt.failed_count += 1
            if attempt.failed_count >= settings.login_max_failures:
                attempt.locked_until = now + timedelta(seconds=settings.login_lock_seconds)
            db.commit()
        _record_login_failure(email)
        # AUTH-03: 이메일이 없든 비밀번호가 틀리든 같은 응답
        raise AppError(401, "UNAUTHORIZED", "이메일 또는 비밀번호가 올바르지 않습니다")
    if attempt:
        attempt.failed_count = 0
        db.commit()
    return TokenOut(access_token=create_access_token(user), expires_in=settings.jwt_expire_minutes * 60)


@router.post("/logout", status_code=204)
def logout(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """AUTH-06: token_version을 올려 이 사용자의 기존 토큰을 모두 무효화한다(모든 기기 로그아웃).
    JWT는 서버가 '지울' 수 없어서, 서버 쪽 버전과 비교하는 방식으로 폐기한다."""
    db.execute(update(User).where(User.id == user.id).values(token_version=User.token_version + 1))
    db.commit()
    return Response(status_code=204)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
