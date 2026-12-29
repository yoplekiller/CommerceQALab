"""8-1 요청 ID·접근 로그: 실제 앱을 ASGI로 직접 호출하고, 마지막에 실제 uvicorn 프로세스의 출력 전체도 확인한다 (DB 없음)."""
import asyncio
import http.client
import json
import logging
import os
import pathlib
import re
import socket
import subprocess
import sys
import time

import pytest
from sqlalchemy.exc import DataError

from app import faults, main
from app.db import get_db
from app.logging_setup import JsonFormatter, request_id_var
from app.main import app
from app.request_context import route_templates

SECRET = "FakeSecretValue1234"
BCRYPT = "$2b$12$abcdefghijklmnopqrstuuFAKEHASHFAKEHASHFAKEHASHFAKEHASH"
MOCK_KEY = "mock_Ab3-_x9ZkQ2LmN7pRtUv1234"


def call(method, path, query=b"", headers=(), body=b"", client=("127.0.0.1", 1)):
    """(상태, 헤더, 본문, 다시 던져진 예외)"""
    sent, raised = [], None
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": query, "root_path": "",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers], "client": client, "server": ("t", 80)}
    messages = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        return messages.pop(0) if messages else await asyncio.Event().wait()

    async def send(m):
        sent.append(m)

    async def run():
        nonlocal raised
        try:
            await app(scope, receive, send)
        except Exception as e:  # Starlette은 500 응답을 보낸 뒤 예외를 다시 던진다 (uvicorn이 받는다)
            raised = e
    asyncio.run(run())
    h = {k.decode().lower(): v.decode() for k, v in sent[0]["headers"]}
    return sent[0]["status"], h, b"".join(m.get("body", b"") for m in sent[1:]), raised


@pytest.fixture
def logs():
    """실제 포맷터로 만든 줄을 모은다 (기록되는 순간에 포맷 → 요청 ID도 실제와 같다)."""
    lines = []

    class Capture(logging.Handler):
        def emit(self, r):
            lines.append(self.format(r))
    h = Capture()
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(h)
    yield lines
    root.removeHandler(h)


@pytest.fixture
def broken_db():
    class Db:
        def __getattr__(self, _):
            def fail(*a, **k):
                raise DataError("SELECT hidden_sql", {"email": "user1@example.com"}, Exception(f"bad integer {BCRYPT} {SECRET}"))
            return fail
    app.dependency_overrides[get_db] = lambda: Db()
    yield
    app.dependency_overrides.pop(get_db)


def access(lines):
    found = [json.loads(x) for x in lines if '"access"' in x]
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize("method, path, status, route", [
    ("GET", "/api/openapi.json", 200, "/api/openapi.json"),
    ("GET", "/api/auth/me", 401, "/api/auth/me"),
    ("GET", "/api/qa/status", 403, "/api/qa/status"),
    ("GET", "/api/products/not-a-number", 422, "/api/products/{product_id}"),
    ("DELETE", "/api/auth/me", 405, "/api/auth/me"),
    ("POST", f"/api/payments/{MOCK_KEY}/cancel", 401, "/api/payments/{payment_key}/cancel"),
    ("GET", f"/nope/{SECRET}", 404, "<unmatched>"),
])
def test_every_response_has_id_matching_access_log(logs, method, path, status, route):
    got, headers, _, raised = call(method, path, query=f"q={SECRET}".encode())
    entry = access(logs)
    assert (got, raised) == (status, None)
    assert re.fullmatch("[0-9a-f]{32}", headers["x-request-id"]) and entry["request_id"] == headers["x-request-id"]
    assert (entry["status"], entry["route"], entry["has_query"]) == (status, route, True)
    assert SECRET not in "".join(logs) and MOCK_KEY not in "".join(logs)


def test_unhandled_error_is_traceable_and_does_not_leak(logs, broken_db):
    status, headers, body, raised = call("GET", "/api/products", query=b"q=user1%40example.com")
    assert status == 500 and isinstance(raised, DataError)
    assert json.loads(body) == {"code": "INTERNAL_ERROR", "message": "서버 오류가 발생했습니다", "detail": None}
    entries = [json.loads(x) for x in logs]
    assert {e["request_id"] for e in entries} == {headers["x-request-id"]}
    assert access(logs)["status"] == 500 and any(e.get("exception", {}).get("type") == "DataError" for e in entries)
    assert not any(s in "".join(logs) for s in (SECRET, BCRYPT, "hidden_sql", "user1"))


def test_injected_fault_response_is_traceable(logs, monkeypatch):
    params = {"status": 500, "path_prefix": "/api/products", "method": "*", "probability": 1.0}
    monkeypatch.setattr(faults, "_cache", {"http.error": params})
    status, headers, _, _ = call("GET", "/api/products/7")
    entry = access(logs)
    assert status == 500 and headers["x-fault-injected"] == "http.error"
    assert entry["request_id"] == headers["x-request-id"] and entry["route"] == "/api/products/{product_id}"


def test_route_templates_are_built_at_startup(monkeypatch):
    """첫 요청이 아니라 시작할 때 만들어야 한다 (요청 중에 만들면 그동안 다른 요청이 모두 멈춘다)."""
    monkeypatch.setattr(main, "seed_if_empty", lambda: None)
    monkeypatch.setattr(faults, "load", lambda **_: None)
    route_templates.cache_clear()

    async def start():
        async with main.lifespan(app):
            return route_templates.cache_info().currsize
    assert asyncio.run(start()) == 1


def test_client_supplied_id_is_ignored_and_ids_are_unique(logs):
    ids = [call("GET", "/api/auth/me", headers=[("X-Request-ID", SECRET)])[1]["x-request-id"] for _ in range(3)]
    assert len(set(ids)) == 3 and SECRET not in "".join(logs) and request_id_var.get() is None


def test_hostile_client_address_and_method(logs):
    call(f"X{SECRET}", "/api/auth/me", client=(f'"}}\n{SECRET}', 0))
    entry = access(logs)
    assert entry["method"] == "OTHER" and entry["client_ip"] == "<invalid>" and SECRET not in "".join(logs)


@pytest.mark.parametrize("env", [
    {"LOG_HMAC_KEY": "short-fake-key"},
    {"LOG_HMAC_KEY": "same-fake-key-same-fake-key-same-key", "JWT_SECRET": "same-fake-key-same-fake-key-same-key"},
    {"LOG_HMAC_KEY": "", "APP_ENV": "production", "JWT_SECRET": "prod-fake-secret-prod-fake-secret-1"},
], ids=["short", "same-as-jwt", "missing-in-production"])
def test_bad_hmac_key_stops_startup_without_printing_it(env):
    r = subprocess.run([sys.executable, "-c", "import app.config"], cwd=pathlib.Path(__file__).parents[1],
                       env={**os.environ, "PYTHONUTF8": "1", **env}, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode != 0 and "LOG_HMAC_KEY" in r.stderr
    assert not any(v in r.stderr for v in env.values() if len(v) > 10)


def test_real_server_output_is_json_without_secrets(tmp_path):
    """uvicorn 기본 접근 로그가 정말 꺼졌는지, 500·WebSocket까지 포함해 프로세스의 stdout·stderr 전체로 확인한다."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "DATABASE_URL": f"postgresql+psycopg://u:{SECRET}@127.0.0.1:1/none?connect_timeout=2", "PYTHONUTF8": "1"}
    files = [open(tmp_path / n, "w", encoding="utf-8") for n in ("out", "err")]  # 파이프는 버퍼가 차면 서버가 멈춘다
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--lifespan", "off"],
                         cwd=pathlib.Path(__file__).parents[1], env=env, stdout=files[0], stderr=files[1])

    def request(path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status, r.getheader("X-Request-ID")
    try:
        for _ in range(100):
            try:
                request("/api/openapi.json")
                break
            except OSError:
                time.sleep(0.2)
        assert request(f"/api/auth/me?token={SECRET}", {"Authorization": f"Bearer {SECRET}"})[0] == 401
        status, failed_id = request(f"/api/products?q={SECRET}")
        assert status == 500
        ws = {"Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}
        assert request(f"/api/ws?q={SECRET}", ws)[0] in (403, 404)
    finally:
        p.terminate()
        p.wait(timeout=20)
        for f in files:
            f.close()
    out, err = ((tmp_path / n).read_text(encoding="utf-8") for n in ("out", "err"))
    entries = [json.loads(line) for line in out.splitlines()]  # 한 줄이라도 JSON이 아니면 실패
    assert SECRET not in out + err and err.strip() == ""
    assert sum(e["log_type"] == "access" and e["request_id"] == failed_id for e in entries) == 1
    assert len([e for e in entries if e.get("exception") and e["request_id"] == failed_id]) >= 1
