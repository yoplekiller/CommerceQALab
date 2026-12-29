"""가상 비밀값을 여러 통로로 보낸 뒤 컨테이너 로그에 남았는지 찾는다 (8단계). 표준 라이브러리만 사용.

  python scripts/check_log_leaks.py [--project commerceqalab] [--web http://localhost:3000] [--api http://localhost:8000]

- 통로마다 다른 무작위 값을 보내므로, 새면 어디서 샜는지 알 수 있다. 일부러 마스킹 규칙이 모르는 형태를 쓴다.
- 로그가 비어 있어도 '누출 0'이 되므로, 보낸 요청이 실제로 로그에 찍혔는지 먼저 확인한다(대조 확인).
- 종료 코드: 0 누출 없음 / 1 누출 / 2 로그를 확인하지 못함(통과 아님)
- PostgreSQL 로그는 알려진 미해결 문제라 건수만 따로 알린다. 누출 없음으로 세지 않는다.
- 로컬 전용: 가상 회원 1명을 만들고, SQLi 취약 모드를 잠깐 켰다가 원래대로 돌린다.
"""
import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--project", default="commerceqalab")
ap.add_argument("--web", default="http://localhost:3000")
ap.add_argument("--api", default="http://localhost:8000")
args = ap.parse_args()
QA = {"X-QA-Token": os.getenv("QA_TOKEN", "local-qa-token")}
for u in (args.web, args.api):
    if urllib.parse.urlsplit(u).hostname not in ("localhost", "127.0.0.1"):
        sys.exit("로컬 주소에만 실행할 수 있습니다")

sent: dict[str, str] = {}
request_ids: list[str] = []
web_requests = 0


def secret(where: str) -> str:
    sent[where] = "zq" + secrets.token_hex(12)
    return sent[where]


def http(base: str, method: str, path: str, headers: dict | None = None, body=None):
    global web_requests
    data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        r = urllib.request.urlopen(req, timeout=15)
    except urllib.error.HTTPError as e:
        r = e
    text = r.read().decode("utf-8", "replace")
    if r.headers.get("X-Request-ID"):
        request_ids.append(r.headers["X-Request-ID"])
    web_requests += base == args.web
    return r.status, text


def raw(base: str, text: str) -> None:
    u = urllib.parse.urlsplit(base)
    with socket.create_connection((u.hostname, u.port or 80), timeout=5) as s:
        s.sendall(text.encode())
        s.settimeout(3)
        try:
            s.recv(4096)
        except OSError:
            pass


def attack(name: str, base: str) -> None:
    def s(where):
        return secret(f"{name}: {where}")
    http(base, "GET", f"/api/products?q={s('쿼리 값')}&{s('쿼리 이름')}=1")
    http(base, "GET", f"/api/nope/{s('없는 API 경로')}")
    http(base, "GET", f"/{s('없는 화면 경로')}")
    http(base, "GET", f"/assets/{s('없는 정적 파일')}.js")
    http(base, "GET", f"/api/products/{s('상품 번호 자리')}")
    http(base, "GET", f"/api/orders/{s('주문 번호 자리')}")
    http(base, "GET", f"/api/orders/x/{s('주문 하위 경로')}")
    http(base, "POST", f"/api/payments/{s('결제 키 자리')}/cancel", body={"reason": s("환불 사유")})
    http(base, "GET", f"/api/qa/mock-pg/{s('QA 결제 키 자리')}")
    http(base, "GET", f"/api//payments/%2e%2e/{s('경로 정규화')}")
    http(base, "GET", "/api/auth/me", {"Authorization": f"Bearer {s('인증 토큰')}", "Cookie": f"a={s('쿠키')}",
                                       "Referer": f"http://x/?k={s('Referer')}", "User-Agent": s("User-Agent"),
                                       "X-Request-ID": s("X-Request-ID"), "X-Forwarded-For": s("X-Forwarded-For")})
    http(base, "GET", "/api/qa/status", {"X-QA-Token": s("QA 토큰")})
    http(base, "POST", "/api/webhooks/mock-pg", {"X-Mock-Signature": s("웹훅 서명")}, {"x": s("웹훅 본문")})
    http(base, "POST", "/api/auth/login", body={"email": f"{s('로그인 이메일')}@example.com", "password": s("로그인 비밀번호")})
    http(base, "POST", "/api/auth/login", body=f"{{broken {s('깨진 JSON')}".encode())
    raw(base, f"{s('HTTP 메서드').upper()} /api/auth/me HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
    letters = "".join(chr(ord("A") + int(c, 16)) for c in secrets.token_hex(10))  # 숫자가 있으면 Nginx가 400으로 먼저 거른다
    sent[f"{name}: 영문 메서드"] = letters.lower()
    raw(base, f"{letters} /api/auth/me HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
    raw(base, f"GET /api/auth/me {s('깨진 요청 줄')}\r\n\r\n")
    raw(base, f"GET /api/ws?q={s('WebSocket 쿼리')} HTTP/1.1\r\nHost: localhost\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
              "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")


attack("web", args.web)
attack("api", args.api)

# 가입 성공 → 저장되는 값도 로그에 없어야 한다
http(args.api, "POST", "/api/auth/register", body={"email": f"{secret('가입 이메일')}@example.com", "password": secret("가입 비밀번호") + "Aa1"})

# 500 예외: DB 오류 메시지 안에 비밀값이 들어가는 상황 (에러 기반 SQLi)
status, text = http(args.api, "GET", "/api/qa/faults", QA)
if status != 200:
    sys.exit(f"QA API를 쓸 수 없습니다 (HTTP {status}). QA_TOKEN을 확인하세요")
was_on = next(f["enabled"] for f in json.loads(text) if f["key"] == "vuln.sqli_search")
try:
    http(args.api, "PUT", "/api/qa/faults/vuln.sqli_search", QA, {"enabled": True})
    q = urllib.parse.quote(f"' AND 1=CAST('{secret('500 예외 메시지')}' AS int) --")
    status, _ = http(args.web, "GET", f"/api/products?q={q}")
finally:
    http(args.api, "PUT", "/api/qa/faults/vuln.sqli_search", QA, {"enabled": was_on})
time.sleep(1.5)

logs = {}
for service in ("api", "web", "db"):
    r = subprocess.run(["docker", "compose", "-p", args.project, "logs", "--no-log-prefix", service], capture_output=True)
    logs[service] = (r.stdout + r.stderr).decode("utf-8", "replace") if r.returncode == 0 else ""

seen = sum(rid in logs["api"] for rid in request_ids)
web_lines = sum(" 1.1" in x or '"' in x for x in logs["web"].splitlines())
print(f"대조 확인: API 요청 {seen}/{len(request_ids)}건이 로그에 있음, Nginx 요청 {web_requests}건 이상 필요 / 로그 {web_lines}줄, 500 예외 유발 {'성공' if status == 500 else '실패'}")
if seen != len(request_ids) or not request_ids or web_lines < web_requests or status != 500:
    print("확인 불가: 로그를 제대로 모으지 못해 판정하지 않습니다")
    sys.exit(2)

leaks = [(svc, where) for svc in ("api", "web") for where, v in sent.items() if v in logs[svc].lower()]
for svc, where in leaks:
    print(f"  누출 [{svc} 로그] {where}")
print(f"API·Nginx 로그 누출: {len(leaks)}건 (가상 비밀값 {len(sent)}개 × 로그 2종)")
known = [w for w, v in sent.items() if v in logs["db"].lower()]
print(f"PostgreSQL 로그 (알려진 미해결 문제): {len(known)}/{len(sent)}개 남음 {known}")
sys.exit(1 if leaks else 0)
