"""요청 ID와 접근 로그 (8단계 8-1).

- 요청 ID는 항상 서버가 만든다. 클라이언트가 보낸 X-Request-ID는 위조·중복·로그 오염이 가능해 쓰지 않는다.
- 경로는 실제 값 대신 라우트 틀(/api/payments/{payment_key}/cancel)로 남긴다. 쿼리와 본문은 기록하지 않는다.
"""
import ipaddress
import logging
import time
import uuid
from functools import lru_cache

from starlette.datastructures import MutableHeaders
from starlette.routing import compile_path

from .logging_setup import request_id_var

HEADER = "X-Request-ID"
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"}
log = logging.getLogger("app.access")


@lru_cache(maxsize=1)
def route_templates(app) -> list:
    """앱 시작 때 미리 호출한다: 처음 만들 때 API 명세 생성으로 이벤트 루프가 수백 ms 멈춘다 (E2E에서 발견)."""
    # 명세에는 없는 문서 화면(/api/docs 등)은 앱에 직접 등록된 경로에서 가져온다
    docs = {r.path for r in app.routes if getattr(r, "path", None)}
    paths = sorted(docs | set(app.openapi()["paths"]), key=lambda p: (p.count("{"), p))  # 고정 경로가 {변수} 경로보다 먼저
    return [(p, compile_path(p)[0]) for p in paths]


def _route_template(scope) -> str:
    route = scope.get("route")
    template = getattr(route, "path_format", None) or getattr(route, "path", None)
    if template:
        return template
    # 장애 주입처럼 라우팅 전에 끝난 요청: 공개 명세의 경로 목록에서 찾는다
    for template, regex in route_templates(scope["app"]):
        if regex.match(scope["path"]):
            return template
    return "<unmatched>"  # 없는 경로는 공격자가 정한 문자열이라 남기지 않는다


def _client_ip(scope) -> str | None:
    client = scope.get("client")
    if not client:
        return None
    try:
        return str(ipaddress.ip_address(client[0]))
    except ValueError:  # 신뢰 프록시의 X-Forwarded-For에는 IP가 아닌 문자열도 올 수 있다
        return "<invalid>"


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        request_id = uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        token = request_id_var.set(request_id)
        started, status = time.perf_counter(), None

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)[HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            # 응답(500)은 바깥의 공통 예외 처리기가 만든다. 그쪽 로그에도 요청 ID가 남도록 contextvar를 되돌리지 않는다
            # (uvicorn은 요청마다 별도 태스크라 다음 요청으로 새지 않는다).
            self._write(scope, 500 if status is None else status, started, error=True)
            raise
        except BaseException:  # 연결 끊김 등으로 취소됨
            self._write(scope, status, started, error=True)
            raise
        self._write(scope, status, started, error=False)
        request_id_var.reset(token)

    @staticmethod
    def _write(scope, status: int | None, started: float, error: bool) -> None:
        try:
            method = scope.get("method")
            log.info("access", extra={"structured": {
                "log_type": "access", "method": method if method in _METHODS else "OTHER",
                "route": _route_template(scope), "status": status, "has_query": bool(scope.get("query_string")),
                "duration_ms": round((time.perf_counter() - started) * 1000, 1), "client_ip": _client_ip(scope),
                "error": error}})
        except Exception:  # 로그 문제로 요청을 실패시키지 않는다
            log.error("access log failed")
