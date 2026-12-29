"""8-2 탐지 규칙과 이벤트 연결 (DB·네트워크 없음). DB가 필요한 연결은 scripts/verify_security_events.py가 실제 스택에서 확인한다."""
import concurrent.futures as cf
import json
import logging
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.security import HTTPAuthorizationCredentials

from app import faults
from app.config import settings
from app.detection import FailureWindow, sqli_rule
from app.errors import AppError
from app.logging_setup import JsonFormatter
from app.models import User
from app.payments.mock_pg import sign
from app.routers.faults_admin import _record_issues
from app.security import get_current_user, require_admin
from app.security_events import detected_attack
from test_request_context import call


@pytest.fixture
def events():
    """기록되는 순간에 실제 포맷터로 만든다 (요청 ID도 실제와 같다)."""
    lines = []

    class Capture(logging.Handler):
        def emit(self, r):
            lines.append(self.format(r))
    h = Capture()
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(h)

    def read():
        out = [json.loads(x) for x in lines]
        assert "[REDACTED]" not in "".join(lines)  # 고정 이름이 비밀값 규칙에 걸려 지워지면 안 된다
        assert not [e for e in out if e.get("message") == "invalid security event dropped"], out
        return [e for e in out if e["log_type"] == "security_event"]
    yield read
    root.removeHandler(h)


# ── SQLi ──

@pytest.mark.parametrize("text, rule", [
    ("' OR '1'='1", "sqli.boolean_condition"), ("' OR 1=1 --", "sqli.boolean_condition"), ('" OR 1=1 --', "sqli.boolean_condition"),
    ("%') and 1<2", "sqli.boolean_condition"), ("admin'--", "sqli.comment_terminator"),
    ("'; DROP TABLE products; --", "sqli.stacked_query"), ("1' UNION SELECT email FROM users --", "sqli.union_select"),
    ("x' uNiOn/**/aLl/**/select 1", "sqli.union_select"), ("'; SELECT pg_sleep(3); --", "sqli.time_delay"),
    ("' || pg_sleep (3) || '", "sqli.time_delay"),
])
def test_sqli_rules(text, rule):
    assert sqli_rule(text) == rule


@pytest.mark.parametrize("text", [None, "", "무선 이어폰", "O'Reilly", "Levi's 501", "union jack", "select", "100% 면", "A--B", "a;b",
                                  "rock 'n' roll and pop", "Tom & Jerry's or Mickey's", "3/4 바지", "x=1 or y=2"])
def test_ordinary_searches_are_not_sqli(text):
    assert sqli_rule(text) is None


# ── 60초 5회 ──

class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def feed(window, clock, times, account="a"):
    out = []
    for t in times:
        clock.now = t
        out.append(window.add(account))
    return out


@pytest.mark.parametrize("times, alerts", [
    ([0, 1, 2, 3], []), ([0, 1, 2, 3, 4], [4]),
    ([0, 1, 2, 3, 59.9], [4]), ([0, 1, 2, 3, 60], []),  # 경계: 정확히 60초 전은 빠진다
    ([0, 1, 2, 3, 4, 5, 6, 30], [4]),  # 계속 5회 이상이면 한 번만
    ([0, 1, 2, 3, 4, 100, 101, 102, 103, 104], [4, 9]),  # 내려갔다가 다시 도달하면 새로 1건
    ([15 * i for i in range(20)], []),  # 15초 간격은 60초 안에 4회
])
def test_failure_window(times, alerts):
    clock = Clock()
    assert [i for i, hit in enumerate(feed(FailureWindow(clock=clock), clock, times)) if hit] == alerts


def test_failure_window_separates_accounts_and_is_bounded():
    clock = Clock()
    w = FailureWindow(max_accounts=3, clock=clock)
    assert not any(w.add(a) for _ in range(4) for a in "abc")
    assert w.add("a") and not w.add("d") and len(w._failures) == 3
    for _ in range(1000):
        w.add("a")
    assert len(w._failures["a"][0]) == 5


def test_failure_window_alerts_once_under_concurrency():
    w = FailureWindow()
    with cf.ThreadPoolExecutor(20) as pool:
        assert sum(pool.map(lambda _: w.add("a"), range(200))) == 1


# ── 토큰·관리자·QA 토큰·웹훅 ──

class Db:
    def __init__(self, user):
        self.user = user

    def get(self, *_):
        return self.user


def token(key=settings.jwt_secret, alg="HS256", minutes=5, **claims):
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": "7", "ver": 0, "iat": now, "exp": now + timedelta(minutes=minutes), **claims}, key, algorithm=alg)


CUSTOMER = User(id=7, role="customer", token_version=0)


@pytest.mark.parametrize("make, category, event, reason", [
    (None, "audit", "auth.token_rejected", "missing"),
    (lambda: token(minutes=-5), "audit", "auth.token_rejected", "expired"),
    (lambda: "not-a-token", "audit", "auth.token_rejected", "malformed"),
    (lambda: token(ver=1), "audit", "auth.token_rejected", "revoked"),
    (lambda: token(key="attacker-key-attacker-key-attacker-1"), "attack", "auth.token_forged", "bad_signature"),
    (lambda: token(key="", alg="none"), "attack", "auth.token_forged", "bad_algorithm"),
], ids=["missing", "expired", "malformed", "revoked", "forged", "alg-none"])
def test_rejected_tokens(events, make, category, event, reason):
    raw = make and make()
    with pytest.raises(AppError) as e:
        get_current_user(raw and HTTPAuthorizationCredentials(scheme="Bearer", credentials=raw), Db(CUSTOMER))
    assert e.value.status == 401
    got, = events()
    assert (got["category"], got["event_type"], got["reason"], got["block"]) == (category, event, reason, "blocked")
    assert raw is None or raw not in json.dumps(got)


def test_valid_token_and_admin_leave_no_event_but_customer_does(events):
    assert get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token()), Db(CUSTOMER)) is CUSTOMER
    require_admin(User(id=1, role="admin"))
    assert events() == []
    with pytest.raises(AppError):
        require_admin(CUSTOMER)
    assert [(e["event_type"], e["user_id"], e["result"]) for e in events()] == [("authz.admin_denied", 7, "unverified")]


def test_requests_link_event_to_response_id(events):
    """실제 요청: 이벤트의 요청 ID가 응답 헤더와 같아야 한다."""
    want = []
    for path, headers, event in [("/api/qa/status", [("X-QA-Token", "wrong")], "authz.qa_token_denied"),
                                 ("/api/qa/status", [], "authz.qa_token_missing"),
                                 ("/api/auth/me", [("Authorization", "Bearer x")], "auth.token_rejected")]:
        want.append((event, call("GET", path, headers=headers)[1]["x-request-id"]))
    for headers, reason in [([], "missing"), ([("X-Mock-Signature", "bad")], "invalid")]:
        status, h, _, _ = call("POST", "/api/webhooks/mock-pg", headers=headers, body=b"{}")
        assert status == 401
        want.append(("webhook.signature_rejected", h["x-request-id"]))
    assert [(e["event_type"], e["request_id"]) for e in events()] == want
    assert [e["reason"] for e in events()[-2:]] == ["missing", "invalid"]
    call("POST", "/api/webhooks/mock-pg", headers=[("X-Mock-Signature", sign(b"{}"))], body=b"{}")  # 서명은 맞고 형식만 틀림
    assert len(events()) == len(want)


# ── 감사·정합성 ──

def test_only_vulnerable_mode_changes_are_audited(events):
    faults._audit_vuln_changes({"vuln.sqli_search": {}}, {"stock.unsafe_reservation": {}, "http.error": {}}, 1, "set")
    faults._audit_vuln_changes({"vuln.sqli_search": {}}, {"vuln.sqli_search": {}}, 1, "set")
    got = {e["target_type"]: (e["category"], e["context"]["enabled"], e["user_id"]) for e in events()}
    assert got == {"vuln.sqli_search": ("audit", False, 1), "stock.unsafe_reservation": ("audit", True, 1)}


def test_every_fault_key_and_integrity_rule_is_a_valid_identifier(events):
    faults._audit_vuln_changes({}, {k: {} for k in faults.CATALOG}, None, "set")
    assert len(events()) == 5  # 취약 모드 5종
    rules = [f"INT-0{i}" for i in range(1, 7)] + ["STATE_MISMATCH", "INT-01"]
    _record_issues([{"rule": r} for r in rules])
    found = {e["rule_id"]: e["context"]["issue_count"] for e in events() if e["category"] == "integrity"}
    assert len(found) == 7 and found["integrity.int-01"] == 2


def test_helper_lets_caller_override_defaults(events):
    detected_attack("x.y", "x.rule", blocked=True, attempt="unknown", severity="low")
    assert [(e["attempt"], e["severity"], e["block"]) for e in events()] == [("unknown", "low", "blocked")]
