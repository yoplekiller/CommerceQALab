"""8-1 민감정보 보호·보안 이벤트 구조 단위 테스트 (DB·네트워크 없음). 값은 모두 가짜."""
import json
import logging
import time

import pytest
from sqlalchemy.exc import DataError

from app import log_safety
from app.log_safety import account_ref, payment_ref, redact
from app.logging_setup import JsonFormatter
from app.security_events import Attempt, Block, Detection, Evidence, Result, SecurityEvent, record

BCRYPT = "$2b$12$abcdefghijklmnopqrstuuFAKEHASHFAKEHASHFAKEHASHFAKEHASH"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"
MOCK_KEY = "mock_Ab3-_x9ZkQ2LmN7pRtUv1234"
EVIDENCE_OK = Evidence("db_state", "payment_rows_for_order", Result.SUCCEEDED, 2)
EVIDENCE_FAIL = Evidence("response_data", "foreign_order_in_body", Result.FAILED, False)


def fmt(msg, *args, exc=None, **extra) -> dict:
    record_ = logging.LogRecord("t", logging.INFO, __file__, 1, msg, args, (type(exc), exc, exc.__traceback__) if exc else None)
    record_.__dict__.update(extra)
    line = JsonFormatter().format(record_)
    assert len(line.splitlines()) == 1
    return json.loads(line)


@pytest.mark.parametrize("text, secret", [
    (f"hash {BCRYPT} end", BCRYPT),
    (f"Authorization: Bearer {JWT}", JWT),
    (f"raw {JWT}", JWT),
    ("Authorization: Basic dGVzdF9zazpmYWtl", "dGVzdF9zazpmYWtl"),
    (f"/api/payments/{MOCK_KEY}/cancel", MOCK_KEY),
    ("GET /v1/payments/tgen_20261207abcdEF", "tgen_20261207abcdEF"),
    ("key test_sk_FAKEKEYFORUNITTEST", "test_sk_FAKEKEYFORUNITTEST"),
    ("user1@example.com failed", "user1@example.com"),
    ("email=user1%40example.com", "user1%40example.com"),
    ('{"password": "Fake Pass, 1234"}', "Fake Pass, 1234"),
    ('{"password": "a\\"b tail"}', "tail"),
    ("password=FakePass1234&x=1", "FakePass1234"),
    ("X-QA-Token: abcdef", "abcdef"),
    ("환불 사유: 010-1234-5678로 연락 주세요", "1234-5678"),
    ("tel 01012345678.", "01012345678"),
    ("tel +82 10-1234-5678", "1234-5678"),
    ("tel +821012345678", "1012345678"),
    ("매장 02-123-4567", "123-4567"),
    ("카드 4111-1111-1111-1111로 결제", "4111-1111"),
    ("card 4111 1111 1111 1111", "1111 1111"),
    ("card=378282246310005", "378282246310005"),
])
def test_redact_removes_known_secret_shapes(text, secret):
    assert secret not in redact(text)


def test_redact_removes_configured_secrets(monkeypatch):
    monkeypatch.setattr(log_safety.settings, "toss_security_key", "0123456789abcdef-configured")
    assert "0123456789abcdef-configured" not in redact("oops 0123456789abcdef-configured")


def test_redact_keeps_ordinary_text():
    assert redact("결제 만료로 취소된 주문: ['ORD-20261207-ABCDE12345']") == "결제 만료로 취소된 주문: ['ORD-20261207-ABCDE12345']"


@pytest.mark.parametrize("text", [
    "ORD-20261229-0101234567", "ORD-20261229-4111111111111111",  # 주문번호 16진수 자리가 모두 숫자인 경우
    "4111111111111112",  # Luhn 불일치 = 카드번호 아님
    "1766966921524",  # 시각(ms)
    "0a01012345678bcdef0123456789abcd",  # 요청 ID
    "amount expected=89000 got=100", "192.168.10.10", "2026-12-29T01:02:03.456",
])
def test_redact_keeps_ids_and_numbers(text):
    assert redact(text) == text


def test_pseudonyms_are_keyed_stable_and_separated(monkeypatch):
    a = account_ref("User1@Example.com")
    assert a == account_ref(" user1@example.com ") and a != account_ref("user2@example.com")
    assert "user1" not in a
    assert payment_ref("same").split("_")[1] != log_safety.pseudonym("same", "acct").split("_")[1]
    monkeypatch.setattr(log_safety, "_key", b"another-key-another-key-another-k")
    assert account_ref("user1@example.com") != a  # 키를 모르면 같은 이메일로도 같은 값을 만들 수 없다


@pytest.mark.parametrize("evil", [
    'x"}\n{"log_type":"security_event","result":"succeeded"}', "\r\n\x00\x1b[31m\x85\u2028\u2029", "\ud800 lone", "%s %d", "\\",
])
def test_hostile_text_stays_one_valid_json_line(evil):
    out = fmt("value=%s", evil)
    assert out["log_type"] == "app" and out["message"].startswith("value=")
    assert fmt("m", structured={"log_type": "access", "x": evil, evil: 1})["log_type"] == "access"


def test_broken_log_call_does_not_dump_arguments():
    out = fmt("%d", "FakePass1234")
    assert out["message"] == "log formatting failed" and "FakePass1234" not in json.dumps(out)
    assert fmt("m", structured={"x": float("nan")})["x"] is None


@pytest.mark.parametrize("text", ["a" * 200_000, "4 " * 100_000, "4" * 200_000, "010-" * 50_000, "a-" * 100_000, "password" * 25_000, '"' * 200_000, "password='" + "\\" * 200_000])
def test_huge_input_is_bounded_in_size_and_time(text):
    started = time.perf_counter()
    assert len(redact(text)) < 2100
    assert time.perf_counter() - started < 0.5


def test_secret_cut_by_truncation_is_not_partially_logged():
    assert "user1" not in redact("x " * 995 + "user1@example.com and more")


def test_exception_log_has_type_and_location_but_no_message():
    try:
        try:
            raise ValueError(f"invalid input syntax: {BCRYPT} unusual-secret")
        except ValueError as inner:
            raise DataError("SELECT secret_sql", {"email": "user1@example.com"}, inner) from inner
    except DataError as e:
        out = fmt("failed", exc=e)
    assert out["exception"]["chain"] == ["DataError", "ValueError"] and "test_log_safety.py" in out["exception"]["frames"][-1]
    text = json.dumps(out)
    assert not any(s in text for s in (BCRYPT, "unusual-secret", "secret_sql", "user1@example.com"))


def test_startup_traceback_message_is_reduced_to_frames():
    out = fmt('Traceback (most recent call last):\n  File "/app/x.py", line 3, in f\n    boom("unusual-secret")\nE: unusual-secret')
    assert out["frames"] == ["/app/x.py:3 f"] and "unusual-secret" not in json.dumps(out)


# ── 이벤트 구조 ──

def test_defaults_claim_nothing():
    d = SecurityEvent("auth.login_failed", "attack").to_dict()
    assert (d["attempt"], d["detection"], d["block"], d["result"]) == ("unknown", "unknown", "unknown", "unverified")


@pytest.mark.parametrize("attempt", list(Attempt))
@pytest.mark.parametrize("detection", list(Detection))
@pytest.mark.parametrize("block", list(Block))
@pytest.mark.parametrize("result, evidence", [(Result.UNVERIFIED, ()), (Result.SUCCEEDED, (EVIDENCE_OK,)), (Result.FAILED, (EVIDENCE_FAIL,))])
def test_four_axes_are_independent(attempt, detection, block, result, evidence):
    d = SecurityEvent("x.y", "attack", source="verifier", rule_id="x.rule", attempt=attempt, detection=detection, block=block,
                      result=result, evidence=evidence).to_dict()
    assert (d["attempt"], d["detection"], d["block"], d["result"]) == (attempt, detection, block, result)


@pytest.mark.parametrize("result", ["succeeded", "failed"])
def test_status_code_and_vuln_mode_cannot_decide_result(result):
    with pytest.raises(ValueError):
        SecurityEvent("sqli.search", "attack", result=result, context={"http_status": 200, "vuln_mode": True})
    for kind in ("http_status", "vuln_mode"):
        with pytest.raises(ValueError):
            Evidence(kind, "c", Result.SUCCEEDED, 200)


def test_result_needs_matching_unopposed_evidence():
    with pytest.raises(ValueError):
        SecurityEvent("x.y", "attack", result="failed", evidence=[EVIDENCE_OK])
    with pytest.raises(ValueError):
        SecurityEvent("x.y", "attack", result="succeeded", evidence=[EVIDENCE_OK, EVIDENCE_FAIL])
    conflicted = SecurityEvent("x.y", "attack", evidence=[EVIDENCE_OK, EVIDENCE_FAIL])  # 엇갈리면 미확정으로 남긴다
    assert conflicted.result is Result.UNVERIFIED


@pytest.mark.parametrize("fields", [
    {"account_ref": "user1@example.com"}, {"payment_ref": MOCK_KEY}, {"reason": "free text FakePass1234"},
    {"user_id": "user1@example.com"}, {"context": {"body": 1}}, {"context": {"http_status": "FakePass1234"}},
    {"subject_request_id": "FakePass1234"}, {"evidence": ["FakePass1234"]}, {"unknown_field": "FakePass1234"},
])
def test_raw_values_are_rejected_without_breaking_or_leaking(fields, caplog):
    assert record("x.y", "attack", **fields) is None  # 예외가 밖으로 나가지 않는다
    lines = [JsonFormatter().format(r) for r in caplog.records]
    assert len(lines) == 1 and "invalid security event dropped" in lines[0]
    assert not any(s in lines[0] for s in ("FakePass1234", "user1@example.com", MOCK_KEY))


def test_record_writes_event(caplog):
    caplog.set_level(logging.INFO)
    event_id = record("idor.order", "attack", attempt="suspected", rule_id="authz.order_owner", detection="detected", block="blocked", user_id=3,
                      account_ref=account_ref("user1@example.com"), subject_request_id="a" * 32)
    out = json.loads(JsonFormatter().format(caplog.records[-1]))
    assert out["event_id"] == event_id and out["log_type"] == "security_event" and out["result"] == "unverified"
    assert out["subject_request_id"] == "a" * 32


@pytest.mark.parametrize("category, result", [("attack", "unverified"), ("audit", "not_applicable"), ("integrity", "not_applicable")])
def test_result_default_follows_category(category, result):
    d = SecurityEvent("x.y", category).to_dict()
    assert (d["category"], d["result"], d["source"], d["schema_version"]) == (category, result, "app", 2)


@pytest.mark.parametrize("category, fields", [
    ("audit", {"result": "unverified"}), ("audit", {"result": "succeeded", "evidence": [EVIDENCE_OK]}),
    ("attack", {"result": "not_applicable"}),
    ("attack", {"detection": "detected"}),  # 규칙 이름 없이 '탐지했다'고 할 수 없다
    ("attack", {"detection": "missed"}),  # 앱은 자기가 놓친 것을 알 수 없다
    ("etc", {}),
])
def test_v2_contradictions_are_rejected(category, fields):
    with pytest.raises(ValueError):
        SecurityEvent("x.y", category, **fields)
    assert record("x.y", category, **fields) is None


def test_evidence_cannot_support_not_applicable():
    with pytest.raises(ValueError):
        Evidence("db_state", "c", "not_applicable")
