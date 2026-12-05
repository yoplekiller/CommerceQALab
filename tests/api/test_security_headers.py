"""SEC-02·05: 화면(nginx) 보안 헤더 + 프론트 코드에 위험한 HTML 삽입 API가 없는지 정적 검사."""
import os
import pathlib
import re

import pytest
import requests

pytestmark = [pytest.mark.security]
WEB = os.getenv("WEB_BASE_URL", "http://localhost:3000").rstrip("/")
FRONT = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "src"


@pytest.mark.req("SEC-02")
@pytest.mark.parametrize("path", ["/", "/orders", "/assets/does-not-exist.js"])
def test_web_security_headers(path):
    r = requests.get(WEB + path, timeout=10)
    h = r.headers
    csp = h["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert "unsafe-eval" not in csp and "unsafe-inline" not in csp and "script-src 'self'" in csp  # 인라인·eval 차단
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert "referrer-policy" in h
    assert re.fullmatch(r"nginx", h.get("server", "nginx")), "서버 버전 노출"


@pytest.mark.req("SEC-02")
def test_api_through_web_has_single_nosniff():
    r = requests.get(WEB + "/api/health", timeout=10)
    assert r.headers["x-content-type-options"] == "nosniff"  # 중복("nosniff, nosniff") 아님


@pytest.mark.req("SEC-02")
def test_frontend_has_no_raw_html_sinks():
    """React 기본 escape를 우회하는 API를 쓰지 않는다 (SEC-02 규칙의 정적 검증)."""
    bad = re.compile(r"dangerouslySetInnerHTML|\.innerHTML\s*=|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function\(")
    hits = [f"{p.name}:{i}" for p in FRONT.rglob("*.ts*") for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if bad.search(line)]
    assert FRONT.exists() and not hits, hits
