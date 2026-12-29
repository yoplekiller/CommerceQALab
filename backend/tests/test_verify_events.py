"""검증 도구의 판정 로직: 이벤트를 일부러 빼면 '미탐지', 로그가 없으면 '수집 실패'로 갈라져야 한다."""
import importlib.util
import json
import pathlib
import sys

import pytest

SCRIPT = pathlib.Path(__file__).parents[2] / "scripts" / "verify_security_events.py"
pytestmark = pytest.mark.skipif(not SCRIPT.exists(), reason="scripts가 없는 환경(백엔드 이미지 안)")
KEY = ("sqli.suspected", "not_blocked")


@pytest.fixture(scope="module")
def v():
    spec = importlib.util.spec_from_file_location("verify_security_events", SCRIPT)
    module = sys.modules[spec.name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def access(rid):
    return {"log_type": "access", "request_id": rid}


def event(rid, event_type="sqli.suspected", block="not_blocked", category="attack"):
    return {"log_type": "security_event", "request_id": rid, "event_type": event_type, "block": block, "category": category,
            "rule_id": "sqli.union_select", "detection": "detected"}


def attack(v, succeeded=False):
    run = v.Run("sqli_search", "vulnerable" if succeeded else "defended", {KEY: 1}, "succeeded" if succeeded else "failed", ids=["a" * 32])
    run.prove("response_data", "rows", succeeded, int(succeeded))
    return run


@pytest.mark.parametrize("succeeded", [True, False])
def test_detected(v, succeeded):
    run = attack(v, succeeded)
    verdict = v.judge(run, [access(run.ids[0]), event(run.ids[0])])
    e = v.verdict_event(run, verdict)
    assert verdict["passed"] and (e["source"], e["detection"], e["block"]) == ("verifier", "detected", "not_blocked")
    assert e["result"] == ("succeeded" if succeeded else "failed") and e["subject_request_id"] == run.ids[0]


@pytest.mark.parametrize("other", [[], [event("b" * 32)], [event("a" * 32, "auth.login_failed")]], ids=["none", "other-request", "other-type"])
def test_removed_event_is_missed_even_if_attack_failed(v, other):
    run = attack(v)
    entries = [access(run.ids[0]), *other]
    assert v.missing_access_logs(run.ids, entries) == []  # 수집은 됐다
    verdict = v.judge(run, entries)
    e = v.verdict_event(run, verdict)
    assert not verdict["passed"] and (e["detection"], e["rule_id"], e["block"], e["result"]) == ("missed", None, "unknown", "failed")


def test_missing_access_log_is_collection_failure(v):
    assert v.missing_access_logs(["a", "b"], [access("a"), event("b")]) == ["b"]
    assert v.missing_access_logs(["a"], []) == ["a"]


def dropped(rid):
    # 앱이 이벤트를 만들려다 실패했을 때 security_events.record()가 남기는 줄 (관측 장애)
    return {"log_type": "app", "level": "ERROR", "request_id": rid, "message": "invalid security event dropped"}


def test_dropped_event_is_inconclusive_not_missed(v):
    """이벤트가 드롭되면 '앱이 놓침(missed)'이 아니라 '관측 장애'다 → 판정하지 않고 INCONCLUSIVE."""
    run = attack(v)  # 방어 sqli, 이벤트 1건을 기대
    entries = [access(run.ids[0]), dropped(run.ids[0])]  # 접근 로그는 있으나 이벤트가 드롭됨
    assert v.missing_access_logs(run.ids, entries) == []  # 수집 자체는 됐다
    verdict = v.judge(run, entries)
    assert verdict["inconclusive"] and not verdict["passed"]
    assert v.verdict_event(run, verdict) is None  # 미탐지로 기록하지 않는다


def test_server_error_on_measured_request_is_inconclusive(v):
    """측정한 요청이 500으로 끝나면 보안 경로가 끝까지 돌았는지 믿을 수 없다 → INCONCLUSIVE."""
    run = attack(v)
    verdict = v.judge(run, [{"log_type": "access", "request_id": run.ids[0], "error": True}])
    assert verdict["inconclusive"]


def test_healthy_run_is_not_inconclusive(v):
    """정상 관측(접근 로그 error 없음 + 이벤트 있음)은 INCONCLUSIVE가 아니다."""
    run = attack(v)
    verdict = v.judge(run, [access(run.ids[0]), event(run.ids[0])])
    assert not verdict["inconclusive"] and verdict["passed"]


def test_main_does_not_judge_when_collection_fails(v, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(v, "execute", lambda: ([attack(v)], []))
    monkeypatch.setattr(v, "collect", lambda *_: ([], ["a" * 32]))
    monkeypatch.setattr(sys, "argv", ["x", "--out", str(tmp_path / "out")])
    assert v.main() == 2
    assert "수집 실패" in capsys.readouterr().out and not (tmp_path / "out").exists()


def test_false_positive_and_wrong_result_fail(v):
    control = v.Run("normal", "control", {}, ids=["a" * 32])
    verdict = v.judge(control, [event("a" * 32)])
    assert verdict["false_positive"] == 1 and not verdict["passed"] and v.verdict_event(control, verdict) is None
    run = attack(v, succeeded=True)
    run.expect_result = "failed"  # 방어 상태인데 뚫린 경우
    assert not v.judge(run, [event(run.ids[0])])["passed"]
    run.prove("db_state", "rows", False, 0)  # 증거가 엇갈리면 확정하지 않는다
    assert v.judge(run, [event(run.ids[0])])["result"] == "unverified"


def test_log_parser_ignores_non_json(v):
    assert v.parse('INFO alembic\n[1]\n{"a": 1}\n' + json.dumps({"b": 2})) == [{"a": 1}, {"b": 2}]
