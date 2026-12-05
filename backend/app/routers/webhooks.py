"""PG 웹훅 수신 (PAY-05). 서명 검증 → 이벤트 ID로 중복 제거 → PG 재조회 후 동기화."""
import hmac
import json

from fastapi import APIRouter, Header, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from ..db import SessionLocal
from ..errors import AppError
from ..models import WebhookEvent
from ..payments.mock_pg import get_gateway, sign
from ..services.payments import sync_from_pg

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


def _process(event: dict) -> dict:
    data = event.get("data") or {}
    with SessionLocal() as db:
        db.add(WebhookEvent(event_id=event["event_id"], event_type=event.get("event_type", ""),
                            payment_key=data.get("payment_key"), payload=event, process_status="RECEIVED"))
        try:
            db.commit()
        except IntegrityError:  # 같은 이벤트 재수신 → 처리하지 않고 횟수만 기록
            db.rollback()
            db.execute(update(WebhookEvent).where(WebhookEvent.event_id == event["event_id"])
                       .values(received_count=WebhookEvent.received_count + 1))
            db.commit()
            return {"result": "DUPLICATE"}
        try:
            status, note = sync_from_pg(db, get_gateway(), data.get("payment_key", ""), "WEBHOOK")
        except Exception as e:  # 처리 실패도 기록한다 (대사로 재처리)
            db.rollback()
            status, note = "FAILED", f"{type(e).__name__}: {e}"[:200]
        db.execute(update(WebhookEvent).where(WebhookEvent.event_id == event["event_id"])
                   .values(process_status=status, note=note))
        db.commit()
    return {"result": status, "note": note}


@router.post("/mock-pg")
async def mock_pg_webhook(request: Request, x_mock_signature: str | None = Header(None)):
    body = await request.body()
    # 위조 웹훅으로 주문을 '결제 완료'로 바꾸는 공격 방지 — 서명 검증 + 어차피 PG에 재조회한다
    if not x_mock_signature or not hmac.compare_digest(x_mock_signature, sign(body)):
        raise AppError(401, "INVALID_SIGNATURE", "웹훅 서명이 올바르지 않습니다")
    try:
        event = json.loads(body)
        # assert로 검증하면 python -O 실행 시 검사가 통째로 사라진다 (Bandit B101, 6단계에서 수정)
        if not isinstance(event.get("event_id"), str):
            raise ValueError("event_id")
    except Exception:
        raise AppError(400, "BAD_REQUEST", "웹훅 형식이 올바르지 않습니다")
    return await run_in_threadpool(_process, event)
