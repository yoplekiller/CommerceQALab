"""구조화 로그 (8단계 8-1): 모든 로그를 한 줄 JSON으로 stdout에 쓴다.

log_type: access(요청 1건) | security_event(보안 이벤트) | app(그 외)
"""
import json
import logging
import re
import sys
import traceback
from contextvars import ContextVar
from datetime import datetime, timezone

from .log_safety import redact

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
_MAX_FRAMES = 30
_FRAME = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<func>\S+)', re.M)


def _clean(value, depth: int = 0):
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and abs(value) != float("inf") else None  # NaN·Infinity는 표준 JSON이 아니다
    if depth < 5 and isinstance(value, dict):
        return {redact(k): _clean(v, depth + 1) for k, v in value.items()}
    if depth < 5 and isinstance(value, (list, tuple)):
        return [_clean(v, depth + 1) for v in value]
    return redact(value)


def _exception(exc: BaseException) -> dict:
    """예외는 종류와 위치만 남긴다. 메시지에는 SQL·파라미터·DB 값(비밀번호 해시 등)이 들어갈 수 있어 기록하지 않는다."""
    chain, seen, current = [], set(), exc
    while current is not None and id(current) not in seen and len(chain) < 10:
        seen.add(id(current))
        chain.append(type(current).__name__)
        current = current.__cause__ or current.__context__
    frames = traceback.extract_tb(exc.__traceback__)[-_MAX_FRAMES:]
    out = {"type": chain[0], "chain": chain, "frames": [f"{f.filename}:{f.lineno} {f.name}" for f in frames]}
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    if isinstance(sqlstate, str) and re.fullmatch(r"[0-9A-Z]{5}", sqlstate):
        out["sqlstate"] = sqlstate
    return out


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # 여기서 예외가 나면 logging이 원본 메시지와 인자를 그대로 stderr에 쓴다 → 반드시 문자열을 돌려준다
        try:
            return self._format(record)
        except Exception:
            return json.dumps({"log_type": "app", "level": "ERROR", "logger": "app.logging", "message": "log formatting failed"})

    def _format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "structured", None)
        out = {"ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
               "level": record.levelname, "logger": record.name, "log_type": "app"}
        out["request_id"] = request_id_var.get()
        if isinstance(fields, dict):
            out.update(_clean(fields))
        else:
            text = record.getMessage()
            if "Traceback (most recent call last)" in text:  # 기동 실패 시 uvicorn이 스택 전체를 메시지로 넘긴다
                out["frames"] = [redact(f"{m['file']}:{m['line']} {m['func']}") for m in _FRAME.finditer(text)][-_MAX_FRAMES:]
                text = "traceback (exception message omitted)"
            out["message"] = redact(text)
        if record.exc_info and record.exc_info[1]:
            out["exception"] = _clean(_exception(record.exc_info[1]))
        # ensure_ascii: 줄바꿈·제어문자·유니코드 줄 구분자가 모두 이스케이프돼 한 이벤트가 항상 한 줄이다
        return json.dumps(out, ensure_ascii=True, allow_nan=False)


class _UvicornWebSocketFilter(logging.Filter):
    """uvicorn은 WebSocket 연결을 쿼리까지 포함한 URL로 기록한다 → 경로를 뺀다."""
    def filter(self, record: logging.LogRecord) -> bool:
        if "WebSocket" in str(record.msg):
            record.msg, record.args = "websocket request (path omitted)", ()
        return True


def setup_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    uvicorn_error = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, _UvicornWebSocketFilter) for f in uvicorn_error.filters):
        uvicorn_error.addFilter(_UvicornWebSocketFilter())
    # 기본 접근 로그는 쿼리와 결제 키가 든 경로를 그대로 남긴다 → 끄고 request_context가 대신 기록한다
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True
