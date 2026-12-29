"""Nginx 접근 로그의 경로 목록이 실제 API와 맞는지 확인한다. nginx.conf의 map을 읽어 같은 순서로 적용한다."""
import pathlib
import re

import pytest

from app.main import app

CONF = pathlib.Path(__file__).parents[2] / "frontend" / "nginx.conf"
pytestmark = pytest.mark.skipif(not CONF.exists(), reason="frontend/nginx.conf가 없는 환경(백엔드 이미지 안)")
SECRET = "zqFakeSecret123"


def logged(uri: str) -> str:
    block = re.search(r"map \$uri \$safe_uri \{(.*?)\n\}", CONF.read_text(encoding="utf-8"), re.S)[1]
    for pattern, output in re.findall(r'^\s*"~([^"]+)" "([^"]+)";', block, re.M):
        if m := re.search(pattern, uri):
            return re.sub(r"\$1", lambda _: m[1] or "", output)
    return re.search(r'default "([^"]+)";', block)[1]


def test_every_api_path_is_logged_as_its_template():
    paths = sorted(app.openapi()["paths"])
    assert len(paths) > 30
    assert {p: logged(re.sub(r"\{[^}]+\}", SECRET, p)) for p in paths} == {p: p for p in paths}


@pytest.mark.parametrize("uri", [f"/{SECRET}", f"/api/{SECRET}", f"/api/orders/x/{SECRET}", f"/api/payments/{SECRET}", f"/assets/{SECRET}.js",
                                 f"/api/auth/me/{SECRET}", f"/x/api/auth/{SECRET}", f"/api/products/1\n{SECRET}", ""])
def test_unknown_paths_never_reach_the_log(uri):
    assert SECRET not in logged(uri)


def test_log_format_uses_only_safe_variables():
    text = CONF.read_text(encoding="utf-8")
    fmt = re.search(r"log_format safe '([^']+)'", text)[1]
    assert set(re.findall(r"\$\w+", fmt)) == {"$remote_addr", "$time_iso8601", "$safe_method", "$safe_uri", "$status", "$body_bytes_sent", "$request_time"}
    assert re.findall(r"access_log\s+\S+\s+(\w+);", text) == ["safe"] and "access_log" in text
