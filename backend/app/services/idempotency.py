"""Idempotency-Key 처리 (PAY-03).

- 처음 온 키: '처리 중' 행을 먼저 커밋하고 실제 처리 → 응답(성공·실패 모두)을 저장
- 같은 키 + 같은 요청: 저장된 응답을 그대로 재생 (재시도해도 결제 1건)
- 같은 키 + 다른 요청: 422 (키 재사용 실수)
- 같은 키가 아직 처리 중: 409 (동시에 두 번 누른 경우)
"""
import hashlib
import json
from collections.abc import Callable

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from ..db import SessionLocal
from ..errors import AppError
from ..models import IdempotencyKey
from ..security_events import audit


def run_idempotent(user_id: int, key: str | None, endpoint: str, payload: dict,
                   handler: Callable[[], tuple[int, object]]) -> JSONResponse:
    if not key or not (8 <= len(key) <= 100):
        raise AppError(400, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key 헤더(8~100자)가 필요합니다")
    req_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    with SessionLocal() as db:
        db.add(IdempotencyKey(user_id=user_id, key=key, endpoint=endpoint, request_hash=req_hash))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            prev = db.scalar(select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key))
            if prev.endpoint != endpoint or prev.request_hash != req_hash:
                audit("payment.idempotency_key_reused", block="blocked", user_id=user_id)
                raise AppError(422, "IDEMPOTENCY_KEY_REUSED", "같은 Idempotency-Key로 다른 요청을 보냈습니다")
            if prev.status_code is None:
                audit("payment.idempotency_in_progress", block="blocked", user_id=user_id)
                raise AppError(409, "IDEMPOTENCY_IN_PROGRESS", "같은 요청을 처리하고 있습니다")
            audit("payment.idempotent_replay", user_id=user_id)
            return JSONResponse(prev.response_body, prev.status_code, headers={"Idempotent-Replayed": "true"})

    try:
        status, body = handler()
        body = jsonable_encoder(body)
    except AppError as e:  # 비즈니스 실패(결제 거절 등)도 저장해 재시도 시 같은 결과를 준다
        status, body = e.status, {"code": e.code, "message": e.message, "detail": e.detail}
    except Exception:
        with SessionLocal() as db:  # 예상 못 한 오류는 키를 지워 재시도할 수 있게 한다
            db.execute(delete(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key))
            db.commit()
        raise

    with SessionLocal() as db:
        row = db.scalar(select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key))
        row.status_code, row.response_body = status, body
        db.commit()
    return JSONResponse(body, status)
