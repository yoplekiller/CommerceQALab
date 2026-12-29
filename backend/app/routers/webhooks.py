"""PG 웹훅 수신 (PAY-05). 서명 검증 → 이벤트 ID로 중복 제거 → PG 재조회 후 동기화."""
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from ..config import settings
from ..db import SessionLocal
from ..errors import AppError
from ..models import WebhookEvent
from ..security_events import audit, detected_attack
from ..payments.mock_pg import MockPG, sign
from ..payments.toss_pg import TossPG, verify_webhook_signature
from ..services.payments import sync_from_pg

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
log = logging.getLogger("app.webhooks")
TOSS_MAX_CLOCK_SKEW = timedelta(minutes=5)


def _process(event: dict, pg) -> dict:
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
            audit("webhook.duplicate", target_type="webhook")
            return {"result": "DUPLICATE"}
        try:
            status, note = sync_from_pg(db, pg, data.get("payment_key", ""), "WEBHOOK")
        except Exception as e:  # 처리 실패도 기록한다 (대사로 재처리)
            db.rollback()
            status, note = "FAILED", f"{type(e).__name__}: {e}"[:200]
        db.execute(update(WebhookEvent).where(WebhookEvent.event_id == event["event_id"])
                   .values(process_status=status, note=note))
        db.commit()
    return {"result": status, "note": note}


def _signature_rejected(target: str, signature: str | None) -> None:
    detected_attack("webhook.signature_rejected", "webhook.signature", blocked=True, target_type=target,
                    reason="invalid" if signature else "missing")


@router.post("/mock-pg")
async def mock_pg_webhook(request: Request, x_mock_signature: str | None = Header(None)):
    body = await request.body()
    # 위조 웹훅으로 주문을 '결제 완료'로 바꾸는 공격 방지 — 서명 검증 + 어차피 PG에 재조회한다
    if not x_mock_signature or not hmac.compare_digest(x_mock_signature, sign(body)):
        _signature_rejected("webhook_mock", x_mock_signature)
        raise AppError(401, "INVALID_SIGNATURE", "웹훅 서명이 올바르지 않습니다")
    try:
        event = json.loads(body)
        # assert로 검증하면 python -O 실행 시 검사가 통째로 사라진다 (Bandit B101, 6단계에서 수정)
        if not isinstance(event.get("event_id"), str):
            raise ValueError("event_id")
    except Exception:
        raise AppError(400, "BAD_REQUEST", "웹훅 형식이 올바르지 않습니다")
    return await run_in_threadpool(_process, event, MockPG())


def _toss_time_ok(transmission_time: str) -> bool:
    """전송 시각이 지금과 5분 넘게 차이 나면 거부(재전송 공격 방지, 토스 문서 권장)."""
    try:
        sent = datetime.fromisoformat(transmission_time)
    except ValueError:
        return False
    if sent.tzinfo is None:
        sent = sent.replace(tzinfo=timezone(timedelta(hours=9)))  # 토스 시각은 KST
    return abs(datetime.now(timezone.utc) - sent) <= TOSS_MAX_CLOCK_SKEW


@router.post("/toss")
async def toss_webhook(
    request: Request,
    signature: str | None = Header(None, alias="tosspayments-webhook-signature"),
    transmission_time: str | None = Header(None, alias="tosspayments-webhook-transmission-time"),
):
    """토스 웹훅 (4단계). 본문은 믿지 않고 paymentKey만 꺼내 토스에 재조회한 뒤 sync_from_pg로 맞춘다.
    - 서명 필수: 토스 문서 "모든 웹훅 이벤트에 서명 헤더가 있다". 처음엔 '없으면 받되 재조회로 방어'였으나
      서명 없는 위조 요청이 우리 서버가 토스 조회 API를 대신 호출하게 만드는 경로라 막았다(2026-12-07 사용자 결정).
    - 서명이 맞아도 전송 시각이 5분 넘게 차이 나면 거부(재전송 공격).
    - PAYMENT_STATUS_CHANGED 본문에는 eventId가 없다 → 본문 SHA-256을 이벤트 ID로 쓴다(재전송 본문은 같다)."""
    body = await request.body()
    if not settings.toss_security_key:  # 검증할 키가 없으면 어떤 웹훅도 믿을 수 없다
        raise AppError(503, "TOSS_NOT_CONFIGURED", "토스 웹훅이 설정되지 않았습니다")
    if not verify_webhook_signature(body, transmission_time or "", signature or "", settings.toss_security_key):
        _signature_rejected("webhook_toss", signature)
        log.warning("toss webhook rejected: signature %s", "invalid" if signature else "missing")
        raise AppError(401, "INVALID_SIGNATURE", "웹훅 서명이 올바르지 않습니다")
    if not _toss_time_ok(transmission_time or ""):
        detected_attack("webhook.stale", "webhook.transmission_time", blocked=True, target_type="webhook_toss")
        raise AppError(401, "STALE_WEBHOOK", "웹훅 전송 시각이 너무 오래되었습니다")
    try:
        raw = json.loads(body)
        data = raw.get("data") or {}
        payment_key = data.get("paymentKey")
        if not isinstance(payment_key, str) or not payment_key:
            raise ValueError("paymentKey")
    except Exception:
        raise AppError(400, "BAD_REQUEST", "웹훅 형식이 올바르지 않습니다")
    if not settings.toss_secret_key:
        raise AppError(503, "TOSS_NOT_CONFIGURED", "토스 결제가 설정되지 않았습니다")
    event = {"event_id": "toss_" + hashlib.sha256(body).hexdigest()[:40], "event_type": str(raw.get("eventType", ""))[:50],
             "data": {"payment_key": payment_key}}
    return await run_in_threadpool(_process, event, TossPG())
