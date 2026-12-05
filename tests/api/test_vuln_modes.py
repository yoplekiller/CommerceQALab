"""SEC-06: 의도적 취약 모드. 기본 꺼짐에서는 막히고, 켜면 실제로 뚫린다는 것을 재현한다.
→ 방어 코드가 '진짜로' 공격을 막고 있다는 증거 + 보안 테스트가 취약점을 잡아낼 수 있다는 증거(뮤테이션 확인)."""
import uuid

import pytest
import requests

from conftest import API, fault, new_customer, place_order

pytestmark = [pytest.mark.security]
UNION = "zzz' UNION SELECT id, email, password_hash, 0, 0 FROM users --"


@pytest.mark.req("SEC-06", "SEC-01")
def test_sqli_search_mode(anon, clean_faults):
    safe = anon.get("/api/products", params={"q": UNION}).json()
    assert safe["total"] == 0

    fault("vuln.sqli_search")
    leaked = anon.get("/api/products", params={"q": UNION}).json()["items"]
    emails = {i["name"] for i in leaked}
    assert "admin@example.com" in emails  # UNION으로 users 테이블 유출
    assert any(i["category"].startswith("$2") for i in leaked)  # bcrypt 해시까지
    everything = anon.get("/api/products", params={"q": "%' OR 1=1 --"}).json()
    assert everything["total"] > 29  # 판매중지 상품까지 노출 (조건 무력화)


@pytest.mark.req("SEC-06", "SEC-03")
def test_idor_orders_mode(clean_faults):
    victim, attacker = new_customer(), new_customer()
    order = place_order(victim, {"무선 이어폰": 1})
    assert attacker.get(f"/api/orders/{order['order_no']}").status_code == 404

    fault("vuln.idor_orders")
    r = attacker.get(f"/api/orders/{order['order_no']}")
    assert r.status_code == 200 and r.json()["order_no"] == order["order_no"]


@pytest.mark.req("SEC-06", "AUTH-06")
def test_no_login_lockout_mode(clean_faults):
    fault("vuln.no_login_lockout")
    email = f"v_{uuid.uuid4().hex[:8]}@example.com"
    requests.post(f"{API}/api/auth/register", json={"email": email, "password": "Abcd1234"}, timeout=10)
    codes = [requests.post(f"{API}/api/auth/login", json={"email": email, "password": "Wrong1234"}).status_code
             for _ in range(10)]
    assert codes == [401] * 10  # 잠금 없음 → 무차별 대입 가능
    assert requests.post(f"{API}/api/auth/login", json={"email": email, "password": "Abcd1234"}).status_code == 200


@pytest.mark.req("SEC-06", "QA-06")
def test_vuln_modes_off_by_default_and_after_reset(clean_faults):
    from conftest import qa
    items = {f["key"]: f for f in qa("GET", "/faults").json()}
    vulns = [k for k in items if k.startswith("vuln.") or "취약" in items[k].get("category", "")]
    assert {"vuln.sqli_search", "vuln.idor_orders", "vuln.no_login_lockout"} <= set(vulns)
    assert not any(items[k]["enabled"] for k in vulns)
