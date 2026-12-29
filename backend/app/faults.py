"""장애 주입 (QA-03~06, SEC-06).

- 모든 장애는 기본 비활성. APP_ENV=production이면 어떤 장애도 동작하지 않는다.
- 설정은 DB(fault_configs)에 저장하고 메모리에 캐시한다 (단일 프로세스 전제 — README 한계 참고).
- HTTP 장애는 미들웨어, 결제·재고·웹훅 장애는 각 도메인 코드의 훅에서 active()로 확인한다.
"""
import asyncio
import random
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from .config import settings
from .db import SessionLocal
from .errors import DEFAULT_CODES, AppError
from .models import FaultConfig
from .security_events import audit

# 키 → (분류, 설명, 기본 파라미터)
CATALOG: dict[str, tuple[str, str, dict[str, Any]]] = {
    "http.error": ("HTTP", "지정 경로에 HTTP 오류 응답", {"status": 500, "path_prefix": "/api/products", "method": "*", "probability": 1.0}),
    "http.latency": ("HTTP", "지정 경로 응답 지연", {"delay_ms": 2000, "path_prefix": "/api/products", "method": "*", "probability": 1.0}),
    "http.timeout": ("HTTP", "응답하지 않다가 504 (클라이언트 타임아웃 재현)", {"timeout_ms": 15000, "path_prefix": "/api/products", "method": "*", "probability": 1.0}),
    "payment.decline": ("결제", "PG 승인 거절 (결제창 시나리오 무시)", {"code": "REJECT_CARD_PAYMENT"}),
    "payment.fail_after_approval": ("결제", "PG 승인 성공 후 주문 반영(DB) 실패", {"compensate": True}),
    "payment.skip_order_update": ("결제", "결제는 저장하고 주문 상태는 안 바꿈 → 주문·결제 상태 불일치", {}),
    "payment.duplicate_guard_off": ("결제·취약", "[취약 모드] 이미 결제된 주문도 다시 승인 → 중복 결제", {}),
    "webhook.duplicate": ("웹훅", "같은 웹훅을 여러 번 전송", {"times": 3}),
    "webhook.drop": ("웹훅", "웹훅 전송 누락", {}),
    "webhook.delay": ("웹훅", "웹훅 지연 전송", {"delay_ms": 3000}),
    "vuln.sqli_search": ("보안·취약", "[취약 모드] 상품 검색어를 SQL 문자열에 그대로 이어붙임 → SQL Injection", {}),
    "vuln.idor_orders": ("보안·취약", "[취약 모드] 주문 상세에서 주인 확인 생략 → 남의 주문 조회(IDOR)", {}),
    "vuln.no_login_lockout": ("보안·취약", "[취약 모드] 로그인 실패 잠금 끔 → 무차별 대입 가능", {}),
    "stock.unsafe_reservation": ("재고·취약", "[취약 모드] 잠금 없이 재고 차감 + 지연 → 동시 주문 시 초과 판매", {"delay_ms": 300}),
}
EXCLUDED_PREFIXES = ("/api/qa", "/api/admin/faults", "/api/health", "/api/webhooks")
HTTP_ERROR_STATUSES = {400, 401, 403, 404, 500}

_cache: dict[str, dict] = {}  # 활성화된 장애만: key → params


def _audit_vuln_changes(before: dict, after: dict, actor_id: int | None, reason: str) -> None:
    for key, (category, _, _) in CATALOG.items():
        if "취약" in category and (key in before) != (key in after):
            audit("config.vuln_mode_changed", severity="high" if key in after else "info", user_id=actor_id, reason=reason,
                  target_type=key, context={"enabled": key in after})


def load(actor_id: int | None = None, reason: str = "reload") -> None:
    """설정을 읽는 유일한 입구라 여기서 취약 모드 변화를 기록한다 → 서버 시작·데이터 초기화로 바뀐 것도 빠지지 않는다.
    actor_id가 없으면 QA 토큰이나 서버가 바꾼 것이다."""
    global _cache
    before = _cache
    with SessionLocal() as db:
        rows = db.scalars(select(FaultConfig).where(FaultConfig.enabled.is_(True))).all()
        _cache = {r.key: {**CATALOG[r.key][2], **(r.params or {})} for r in rows if r.key in CATALOG}
    _audit_vuln_changes(before, _cache, actor_id, reason)


def active(key: str) -> dict | None:
    """활성화돼 있으면 파라미터, 아니면 None. 운영 환경에서는 항상 None."""
    if settings.is_production:
        return None
    return _cache.get(key)


def enabled(key: str) -> bool:
    """켜짐 여부만. 파라미터 없는 장애는 active()가 빈 dict {}를 돌려줘서 `if active(...)`가 거짓이 된다 —
    그래서 켜짐 확인은 반드시 이 함수(또는 `is not None`)로 한다. (2026-12-05 실제로 이 버그로 장애 3종이 안 켜졌음)"""
    return active(key) is not None


def _validate(key: str, params: dict) -> dict:
    defaults = CATALOG[key][2]
    unknown = set(params) - set(defaults)
    if unknown:
        raise AppError(422, "INVALID_FAULT_PARAMS", f"알 수 없는 파라미터: {sorted(unknown)}")
    merged = {**defaults, **params}
    for name, default in defaults.items():
        value = merged[name]
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) if isinstance(default, (int, float)) and not isinstance(default, bool) else isinstance(value, type(default))
        if not ok:
            raise AppError(422, "INVALID_FAULT_PARAMS", f"{name}의 타입이 올바르지 않습니다")
    if key == "http.error" and merged["status"] not in HTTP_ERROR_STATUSES:
        raise AppError(422, "INVALID_FAULT_PARAMS", f"status는 {sorted(HTTP_ERROR_STATUSES)} 중 하나")
    if "path_prefix" in merged:
        p = merged["path_prefix"]
        if not p.startswith("/api") or any(p.startswith(x) or x.startswith(p) for x in EXCLUDED_PREFIXES):
            raise AppError(422, "INVALID_FAULT_PARAMS",
                           f"path_prefix는 /api 하위여야 하고 장애 관리·QA·헬스체크 경로를 덮을 수 없습니다 {EXCLUDED_PREFIXES}")
    for name in ("delay_ms", "timeout_ms"):
        if name in merged and not (0 <= merged[name] <= 60000):
            raise AppError(422, "INVALID_FAULT_PARAMS", f"{name}는 0~60000")
    if "probability" in merged and not (0 <= merged["probability"] <= 1):
        raise AppError(422, "INVALID_FAULT_PARAMS", "probability는 0~1")
    if "times" in merged and not (1 <= merged["times"] <= 10):
        raise AppError(422, "INVALID_FAULT_PARAMS", "times는 1~10")
    return merged


def list_all() -> list[dict]:
    with SessionLocal() as db:
        rows = {r.key: r for r in db.scalars(select(FaultConfig))}
    out = []
    for key, (category, desc, defaults) in CATALOG.items():
        r = rows.get(key)
        out.append({"key": key, "category": category, "description": desc, "enabled": bool(r and r.enabled),
                    "params": {**defaults, **((r.params or {}) if r else {})}})
    return out


def set_fault(key: str, enabled: bool, params: dict | None, actor_id: int | None = None) -> dict:
    if key not in CATALOG:
        raise AppError(404, "NOT_FOUND", f"알 수 없는 장애: {key}")
    if settings.is_production:
        raise AppError(403, "FORBIDDEN", "운영 환경에서는 장애를 켤 수 없습니다")
    merged = _validate(key, params or {})
    with SessionLocal() as db:
        row = db.get(FaultConfig, key) or FaultConfig(key=key)
        row.enabled, row.params = enabled, merged
        db.merge(row)
        db.commit()
    load(actor_id, "set")
    return next(f for f in list_all() if f["key"] == key)


def reset_all(actor_id: int | None = None) -> None:
    with SessionLocal() as db:
        db.query(FaultConfig).delete()
        db.commit()
    load(actor_id, "reset")


def _match(params: dict, request: Request) -> bool:
    return (request.url.path.startswith(params["path_prefix"])
            and params["method"] in ("*", request.method)
            and random.random() < params["probability"])  # nosec B311 - 장애 발생 확률용, 보안 용도 아님


async def http_fault_middleware(request: Request, call_next):
    path = request.url.path
    if not _cache or not path.startswith("/api") or path.startswith(EXCLUDED_PREFIXES):
        return await call_next(request)

    p = active("http.timeout")
    if p and _match(p, request):
        await asyncio.sleep(p["timeout_ms"] / 1000)
        return _fault_response(504, "GATEWAY_TIMEOUT", "http.timeout", "[장애 주입] 응답 시간 초과")
    p = active("http.latency")
    if p and _match(p, request):
        await asyncio.sleep(p["delay_ms"] / 1000)
    p = active("http.error")
    if p and _match(p, request):
        status = p["status"]
        return _fault_response(status, DEFAULT_CODES.get(status, "INTERNAL_ERROR"), "http.error", f"[장애 주입] HTTP {status}")
    return await call_next(request)


def _fault_response(status: int, code: str, fault: str, message: str) -> JSONResponse:
    # 테스터가 '진짜 오류'와 '주입한 오류'를 구분할 수 있게 헤더로 표시
    return JSONResponse({"code": code, "message": message, "detail": {"fault": fault}}, status,
                        headers={"X-Fault-Injected": fault})
