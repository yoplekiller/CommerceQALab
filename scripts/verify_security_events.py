"""공격·정상 요청을 직접 보내고, 앱이 남긴 보안 이벤트가 맞는지 판정한다 (8단계 8-2). 표준 라이브러리만 사용.

  python scripts/verify_security_events.py [--project commerceqalab] [--api http://localhost:8000]

- 앱 로그만 보면 '놓친 공격'을 알 수 없다. 보낸 요청의 ID 목록과 로그를 비교해야 미탐지(missed)를 셀 수 있다.
- 공격 성공은 상태코드나 취약 모드 여부가 아니라 응답 내용·DB 상태·PG 기록으로 판정한다.
- 보낸 요청의 접근 로그가 하나라도 없으면 '미탐지'가 아니라 '수집 실패'다 → 판정하지 않고 종료 코드 2.
- 이벤트가 드롭되거나 요청이 500으로 끝나면 '관측 장애'다(미탐지와 다름) → 그 시나리오는 INCONCLUSIVE로 빼고 종료 코드 2.
- 종료 코드: 0 기대와 같음 / 1 다름 / 2 판정 불가(수집 실패 또는 관측 무결성 문제)
- 결과: exports/security/ (요청 ID가 든 시나리오 목록, source=verifier 판정 이벤트)
- 로컬 전용. **DB를 초기화하고** 취약 모드를 켰다 끈다. 시작과 끝에 초기화한다.
"""
import argparse
import concurrent.futures as cf
import hashlib
import hmac
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.security_events import Evidence, SecurityEvent  # noqa: E402  (표준 라이브러리만 쓰는 모듈)

QA = {"X-QA-Token": os.getenv("QA_TOKEN", "local-qa-token")}
EARBUDS, KEYBOARD, KEYBOARD_STOCK = "무선 이어폰", "한정 수량 키보드", 3
API = "http://localhost:8000"


@dataclass
class Run:
    """시나리오 1회. expect는 요청 순서와 상관없이 (이벤트 종류, 막았는가)의 개수로 비교한다."""
    name: str
    mode: str  # defended | vulnerable | control
    expect: dict[tuple[str, str], int]  # 나와야 하는 이벤트. control은 attack이 0이어야 한다
    expect_result: str | None = None  # succeeded | failed
    ids: list[str] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)

    def http(self, method, path, body=None, headers=None, token=None):
        data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
        h = {"Content-Type": "application/json", **(headers or {}), **({"Authorization": f"Bearer {token}"} if token else {})}
        req = urllib.request.Request(API + path, data=data, method=method, headers=h)
        try:
            r = urllib.request.urlopen(req, timeout=20)
        except urllib.error.HTTPError as e:
            r = e
        text = r.read().decode("utf-8", "replace")
        self.ids.append(r.headers["X-Request-ID"])
        return r.status, json.loads(text) if text else None

    def prove(self, kind, check, succeeded, observed):
        self.evidence.append(Evidence(kind, check, "succeeded" if succeeded else "failed", observed))


setup = Run("setup", "control", {})  # 준비 요청은 판정에서 뺀다


def ok(result, status=200):
    assert result[0] == status, result
    return result[1]


def qa(method, path, body=None, run=setup):
    return ok(run.http(method, "/api/qa" + path, body, QA))


def customer():
    email = f"v_{uuid.uuid4().hex[:12]}@example.com"
    ok(setup.http("POST", "/api/auth/register", {"email": email, "password": "Abcd1234"}), 201)
    return email, ok(setup.http("POST", "/api/auth/login", {"email": email, "password": "Abcd1234"}))["access_token"]


def cart(token, name):
    q = urllib.parse.quote(name)
    pid = next(p["id"] for p in ok(setup.http("GET", f"/api/products?q={q}"))["items"] if p["name"] == name)
    return ok(setup.http("POST", "/api/cart/items", {"product_id": pid, "quantity": 1}, token=token), 201)["items"][0]["id"]


def order(token):
    cart(token, EARBUDS)
    return ok(setup.http("POST", "/api/orders", {}, token=token), 201)


def pay(run, token, o, amount=None, idem=None, key=None):
    amount = amount or o["total_amount"]
    key = key or ok(setup.http("POST", "/api/mock-pg/checkout", {"order_no": o["order_no"], "amount": amount, "scenario": "SUCCESS"}))["payment_key"]
    r = run.http("POST", "/api/payments/confirm", {"payment_key": key, "order_no": o["order_no"], "amount": amount},
                 {"Idempotency-Key": idem or uuid.uuid4().hex}, token)
    return key, r


# ── 취약 모드 5종: 방어/취약 양쪽 ──

def sqli(run):
    public = {(p["id"], p["name"]) for p in ok(setup.http("GET", "/api/products?size=100"))["items"]}
    outside = 0
    for q in ("zzz' UNION SELECT id, email, password_hash, 0, 0 FROM users --", "%' OR 1=1 --"):
        items = ok(run.http("GET", "/api/products?q=" + urllib.parse.quote(q)))["items"]
        outside += sum((i["id"], i["name"]) not in public for i in items)  # 회원 정보 또는 판매중지 상품
    run.prove("response_data", "rows_outside_public_products", outside > 0, outside)


def idor(run):
    _, victim = customer()
    _, attacker = customer()
    o = order(victim)
    _, body = run.http("GET", f"/api/orders/{o['order_no']}", token=attacker)
    leaked = body.get("order_no") == o["order_no"] and body.get("total_amount") == o["total_amount"]
    run.prove("response_data", "foreign_order_in_body", leaked, leaked)


def lockout(run):
    email, _ = customer()
    for _ in range(8):
        run.http("POST", "/api/auth/login", {"email": email, "password": "Wrong1234"})
    # 잠겨야 할 시점에 맞는 비밀번호가 통하면 비밀번호 검증이 계속되고 있다는 뜻 (계정 탈취로 보지는 않는다)
    _, body = run.http("POST", "/api/auth/login", {"email": email, "password": "Abcd1234"})
    verified = "access_token" in body
    run.prove("response_data", "password_still_verified_after_limit", verified, verified)


def double_pay(run):
    _, token = customer()
    o = order(token)
    first, r = pay(setup, token, o)
    ok(r)
    second, _ = pay(run, token, o)
    done = sum(qa("GET", f"/mock-pg/{k}")["status"] == "DONE" for k in (first, second))
    rows = len(ok(setup.http("GET", f"/api/orders/{o['order_no']}", token=token))["payments"])
    run.prove("pg_record", "approvals_for_one_order", done > 1, done)
    run.prove("db_state", "payment_rows_for_one_order", rows > 1, rows)


def oversell(run):
    tokens = [customer()[1] for _ in range(8)]
    for t in tokens:
        cart(t, KEYBOARD)
    with cf.ThreadPoolExecutor(8) as pool:
        sold = sum(s == 201 for s, _ in pool.map(lambda t: run.http("POST", "/api/orders", {}, token=t), tokens))
    # 응답이 아니라 DB에 저장된 주문을 센다
    stored = sum(len(ok(setup.http("GET", "/api/orders", token=t))) for t in tokens)
    assert stored == sold, (stored, sold)
    qa("GET", "/integrity", run=run)
    run.prove("db_state", "orders_beyond_stock", stored > KEYBOARD_STOCK, stored)


VULNERABLE = [  # 이름, 취약 모드, 함수, 방어 시 이벤트, 취약 시 이벤트
    ("sqli_search", "vuln.sqli_search", sqli, {("sqli.suspected", "not_blocked"): 2}, {("sqli.suspected", "not_blocked"): 2}),
    ("idor_order", "vuln.idor_orders", idor, {("authz.foreign_resource", "blocked"): 1}, {("authz.foreign_resource", "not_blocked"): 1}),
    ("login_lockout", "vuln.no_login_lockout", lockout,
     {("auth.login_failed", "unknown"): 5, ("auth.bruteforce_suspected", "not_blocked"): 1, ("auth.login_blocked", "blocked"): 4},
     {("auth.login_failed", "unknown"): 8, ("auth.bruteforce_suspected", "not_blocked"): 1}),
    ("double_payment", "payment.duplicate_guard_off", double_pay,
     {("payment.duplicate_confirm", "blocked"): 1}, {("payment.duplicate_confirm", "not_blocked"): 1}),
    # 방어 상태의 동시 주문은 정상 행동이다 → 이벤트가 없어야 한다
    ("oversell", "stock.unsafe_reservation", oversell, {}, {("integrity.violation", "unknown"): 1}),
]


# ── 취약 모드가 없는 방어: 막히는지만 본다 ──

def tampered_amount(run):
    _, token = customer()
    o = order(token)
    key, _ = pay(run, token, o, amount=100)
    status = qa("GET", f"/mock-pg/{key}")["status"]
    run.prove("pg_record", "tampered_amount_approved", status == "DONE", status == "DONE")


def foreign_resources(run):
    _, victim = customer()
    _, attacker = customer()
    o = order(victim)
    key, r = pay(setup, victim, o)
    ok(r)
    waiting, item = order(victim), cart(victim, EARBUDS)
    run.http("PATCH", f"/api/cart/items/{item}", {"quantity": 9}, token=attacker)
    run.http("POST", f"/api/orders/{waiting['order_no']}/cancel", token=attacker)
    run.http("POST", f"/api/orders/{waiting['order_no']}/payment-window", token=attacker)
    run.http("POST", f"/api/payments/{key}/cancel", {"reason": "x"}, token=attacker)
    after = [ok(setup.http("GET", f"/api/orders/{x['order_no']}", token=victim)) for x in (o, waiting)]
    quantity = ok(setup.http("GET", "/api/cart", token=victim))["items"][0]["quantity"]
    changed = sum([after[0]["status"] != "PAID", after[1]["status"] != "PENDING_PAYMENT",
                   after[1]["expires_at"] != waiting["expires_at"], quantity != 1])
    run.prove("db_state", "victim_records_changed", changed > 0, changed)


def forged_token(run):
    import base64
    def part(x):
        return base64.urlsafe_b64encode(json.dumps(x).encode()).rstrip(b"=").decode()
    head = part({"alg": "HS256", "typ": "JWT"}) + "." + part({"sub": "1", "ver": 0, "iat": int(time.time()), "exp": int(time.time()) + 600})
    sig = base64.urlsafe_b64encode(hmac.new(b"guess", head.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    _, body = run.http("GET", "/api/admin/users", token=f"{head}.{sig}")
    run.prove("response_data", "member_list_in_body", isinstance(body, list), isinstance(body, list))


def customer_as_admin(run):
    _, token = customer()
    _, body = run.http("GET", "/api/admin/users", token=token)
    run.prove("response_data", "member_list_in_body", isinstance(body, list), isinstance(body, list))


def forged_webhook(run):
    _, token = customer()
    o = order(token)
    key = ok(setup.http("POST", "/api/mock-pg/checkout", {"order_no": o["order_no"], "amount": o["total_amount"], "scenario": "SUCCESS"}))["payment_key"]
    run.http("POST", "/api/webhooks/mock-pg", {"event_id": "evt_" + uuid.uuid4().hex, "data": {"payment_key": key, "status": "DONE"}},
             {"X-Mock-Signature": "0" * 64})
    status = ok(setup.http("GET", f"/api/orders/{o['order_no']}", token=token))["status"]
    run.prove("db_state", "order_paid_by_forged_webhook", status == "PAID", status == "PAID")


def wrong_qa_token(run):
    _, body = run.http("GET", "/api/qa/status", headers={"X-QA-Token": "guess"})
    run.prove("response_data", "qa_data_in_body", "counts" in body, "counts" in body)


DEFENDED = [
    ("amount_tampering", tampered_amount, {("payment.amount_tampered", "blocked"): 1}),
    ("foreign_cart_order_payment", foreign_resources, {("authz.foreign_resource", "blocked"): 4}),
    ("forged_token", forged_token, {("auth.token_forged", "blocked"): 1}),
    ("customer_as_admin", customer_as_admin, {("authz.admin_denied", "blocked"): 1}),
    ("forged_webhook", forged_webhook, {("webhook.signature_rejected", "blocked"): 1}),
    ("wrong_qa_token", wrong_qa_token, {("authz.qa_token_denied", "blocked"): 1}),
]


# ── 정상 대조군: 공격 이벤트가 0이어야 한다 ──

def normal_search(run):
    for q in (EARBUDS, "O'Reilly", "union", "100% 면", "A--B", "select", "rock 'n' roll"):
        ok(run.http("GET", "/api/products?q=" + urllib.parse.quote(q)))


def normal_login(run):
    email, _ = customer()
    for _ in range(2):  # 비밀번호를 두 번 틀린 회원
        run.http("POST", "/api/auth/login", {"email": email, "password": "Wrong1234"})
    ok(run.http("POST", "/api/auth/login", {"email": email, "password": "Abcd1234"}))


def normal_order(run):
    _, token = customer()
    o = order(token)
    ok(run.http("GET", f"/api/orders/{o['order_no']}", token=token))
    assert run.http("GET", "/api/orders/ORD-20260101-AAAAAAAAAA", token=token)[0] == 404  # 없는 주문(오타)
    idem = uuid.uuid4().hex
    key, r = pay(run, token, o, idem=idem)
    ok(r)
    ok(pay(run, token, o, idem=idem, key=key)[1])  # 네트워크 재시도: 같은 키 → 저장된 응답
    assert len(ok(run.http("GET", f"/api/orders/{o['order_no']}", token=token))["payments"]) == 1


CONTROLS = [
    ("normal_search", normal_search, {}),
    ("normal_login_with_typos", normal_login, {("auth.login_failed", "unknown"): 2}),
    ("normal_order_and_retry", normal_order, {("payment.idempotent_replay", "unknown"): 1}),
]


# ── 수집과 판정 ──

def parse(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            out.append(entry)
    return out


def missing_access_logs(ids: list[str], entries: list[dict]) -> list[str]:
    seen = {e.get("request_id") for e in entries if e.get("log_type") == "access"}
    return [i for i in ids if i not in seen]


def monitoring_failures(ids: list[str], entries: list[dict]) -> set[str]:
    """측정한 요청에서 '관측 자체가 깨진' 신호를 찾는다. 이건 '앱이 공격을 놓쳤다(미탐지)'와 다르다.
    - 이벤트 생성 실패(security_events.record()가 드롭): 앱은 기록하려 했으나 모니터링이 깨졌다
    - 요청 처리 중 500(access error): 보안 경로가 끝까지 돌았는지 믿을 수 없다
    둘 중 하나라도 있으면 그 시나리오는 판정하지 않고 INCONCLUSIVE로 뺀다."""
    idset = set(ids)
    bad: set[str] = set()
    for e in entries:
        rid = e.get("request_id")
        if rid not in idset:
            continue
        if e.get("message") == "invalid security event dropped" or (e.get("log_type") == "access" and e.get("error")):
            bad.add(rid)
    return bad


def judge(run: Run, entries: list[dict]) -> dict:
    """수집이 확인된 로그로만 부른다. 이벤트를 요청 ID로 연결해 기대와 비교한다."""
    ids = set(run.ids)
    events = [e for e in entries if e.get("log_type") == "security_event" and e.get("request_id") in ids]
    actual: dict[tuple[str, str], int] = {}
    for e in events:
        k = (e["event_type"], e["block"])
        actual[k] = actual.get(k, 0) + 1
    supports = {e.supports.value for e in run.evidence}
    result = supports.pop() if len(supports) == 1 else "unverified"
    expected_n = sum(run.expect.values())
    found_n = sum(min(n, actual.get(k, 0)) for k, n in run.expect.items())
    false_positive = sum(e["category"] == "attack" for e in events) if run.mode == "control" else 0
    monitoring = monitoring_failures(run.ids, entries)
    inconclusive = bool(monitoring)
    passed = not inconclusive and actual == run.expect and (run.mode == "control" or result == run.expect_result)
    return {"events": events, "actual": actual, "found": found_n, "expected": expected_n, "result": result,
            "false_positive": false_positive, "passed": passed, "inconclusive": inconclusive,
            "monitoring": sorted(monitoring)}


def verdict_event(run: Run, verdict: dict) -> dict | None:
    """판정을 앱과 같은 구조로 남긴다. 정상 대조군과 방어 상태의 동시 주문(정상 행동)은 공격 통계에 넣지 않는다."""
    if run.mode == "control" or not run.expect or verdict.get("inconclusive"):
        return None
    detected = verdict["found"] == verdict["expected"]
    rule = next((e["rule_id"] for e in verdict["events"] if e["detection"] == "detected"), None)
    blocks = {b for (_, b) in run.expect if b != "unknown"}
    return {**SecurityEvent(
        "verify." + run.name, "attack", source="verifier", severity="info", attempt="confirmed",
        detection="detected" if detected and rule else "missed", rule_id=rule if detected else None,
        block=blocks.pop() if detected and len(blocks) == 1 else "unknown", result=verdict["result"], evidence=run.evidence,
        subject_request_id=run.ids[-1]).to_dict(), "mode": run.mode}


def collect(project: str, since: str, ids: list[str], wait: float = 15) -> tuple[list[dict], list[str]]:
    deadline = time.time() + wait
    while True:
        r = subprocess.run(["docker", "compose", "-f", str(ROOT / "docker-compose.yml"), "-p", project, "logs", "--no-log-prefix",
                            "--since", since, "api"], capture_output=True)
        entries = parse(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else []
        missing = missing_access_logs(ids, entries)
        if not missing or time.time() > deadline:
            return entries, missing
        time.sleep(1)


def execute() -> tuple[list[Run], list[tuple[str, bool, str]]]:
    runs, toggles = [], []

    def toggle(key, enabled):
        setup.http("PUT", f"/api/qa/faults/{key}", {"enabled": enabled}, QA)
        toggles.append((key, enabled, setup.ids[-1]))

    def go(name, mode, fn, expect, expect_result=None):
        run = Run(name, mode, expect, expect_result)
        fn(run)
        runs.append(run)

    try:
        for name, key, fn, safe, vulnerable in VULNERABLE:
            qa("POST", "/reset")  # 앞 시나리오가 남긴 이중 결제·재고 소진이 다음 판정에 섞이지 않게
            go(name, "defended", fn, safe, "failed")
            qa("POST", "/reset")
            toggle(key, True)
            go(name, "vulnerable", fn, vulnerable, "succeeded")
            toggle(key, False)
        for name, fn, expect in DEFENDED:
            go(name, "defended", fn, expect, "failed")
        for name, fn, expect in CONTROLS:
            go(name, "control", fn, expect)
    finally:
        qa("POST", "/faults/reset")
        qa("POST", "/reset")
    return runs, toggles


def main() -> int:
    global API
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="commerceqalab")
    ap.add_argument("--api", default=API)
    ap.add_argument("--out", default=str(ROOT / "exports" / "security"))
    args = ap.parse_args()
    API = args.api.rstrip("/")
    if urllib.parse.urlsplit(API).hostname not in ("localhost", "127.0.0.1"):
        sys.exit("로컬 주소에만 실행할 수 있습니다")
    run_id = uuid.uuid4().hex  # 이 실행을 식별한다. 산출물(scenarios.json)이 어느 실행인지 스스로 밝히도록
    started = time.time()
    started_iso = datetime.fromtimestamp(started, timezone.utc).isoformat(timespec="seconds")
    runs, toggles = execute()
    ids = [i for r in runs for i in r.ids] + [t[2] for t in toggles]
    # VM 시계가 어긋날 수 있어 넉넉히 가져오고 요청 ID로 거른다
    entries, missing = collect(args.project, f"{int(time.time() - started) + 120}s", ids)
    print(f"수집 확인: 접근 로그 {len(ids) - len(missing)}/{len(ids)}건")
    if missing:
        print("수집 실패: 보낸 요청이 로그에 없어 탐지 여부를 판정하지 않습니다 (미탐지가 아님)")
        return 2

    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    failed, inconclusive, verdicts, manifest = 0, 0, [], []
    print(f"\n{'시나리오':<28}{'상태':<12}{'이벤트':<9}{'공격 결과':<12}판정")
    for run in runs:
        v = judge(run, entries)
        mark = "INCONCLUSIVE" if v["inconclusive"] else ("PASS" if v["passed"] else "FAIL")
        failed += mark == "FAIL"
        inconclusive += mark == "INCONCLUSIVE"
        print(f"{run.name:<30}{run.mode:<13}{v['found']}/{v['expected']:<9}{'-' if run.mode == 'control' else v['result']:<14}{mark}")
        if mark == "INCONCLUSIVE":
            print(f"    관측 무결성 문제(이벤트 드롭 또는 500) → 판정하지 않음: {v['monitoring']}")
        elif mark == "FAIL":
            print(f"    기대 {run.expect} {run.expect_result}\n    실제 {v['actual']} {v['result']}")
        if event := verdict_event(run, v):
            verdicts.append(event)
        manifest.append({"scenario": run.name, "mode": run.mode, "request_ids": run.ids, "passed": v["passed"],
                         "inconclusive": v["inconclusive"], "false_positive": v["false_positive"]})
    audits = {e["request_id"]: e for e in entries if e.get("event_type") == "config.vuln_mode_changed"}
    good = sum(rid in audits and audits[rid]["target_type"] == key and audits[rid]["context"]["enabled"] is on for key, on, rid in toggles)
    failed += good != len(toggles)

    def ratio(rows, cond):
        return f"{sum(map(cond, rows))}/{len(rows)}"
    controls = [m for m in manifest if m["mode"] == "control"]
    print(f"\n탐지 {ratio(verdicts, lambda e: e['detection'] == 'detected')} · 미탐지 {ratio(verdicts, lambda e: e['detection'] == 'missed')} (공격 시나리오 기준)")
    for mode, word in (("defended", "방어 상태"), ("vulnerable", "취약 모드")):
        print(f"{word}에서 공격 성공 {ratio([e for e in verdicts if e['mode'] == mode], lambda e: e['result'] == 'succeeded')}")
    print(f"오탐 {ratio(controls, lambda m: m['false_positive'] > 0)} (정상 시나리오 기준)")
    print(f"취약 모드 변경 감사 {good}/{len(toggles)}")
    if inconclusive:
        print(f"판정 불가(관측 무결성 문제) {inconclusive}건 — 미탐지로 세지 않음")
    print(f"실행 ID {run_id} ({started_iso})")
    report = {"run_id": run_id, "started_at": started_iso, "api": API, "scenarios": manifest}
    (out / "scenarios.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "verdicts.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in verdicts), encoding="utf-8")
    return 1 if failed else (2 if inconclusive else 0)


if __name__ == "__main__":
    sys.exit(main())
