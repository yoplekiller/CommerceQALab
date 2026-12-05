"""보안 테스트 페이로드 세트 (SEC-01·02). 새 페이로드는 여기에만 추가하면 모든 대상 입력에 적용된다."""

SQLI = [
    "' OR '1'='1",
    "' OR 1=1 --",
    "\" OR 1=1 --",
    "' OR ''='",
    "admin'--",
    "%' AND 1=1 --",
    "\' OR 1=1 --",
    "'; DROP TABLE products; --",
    "1' UNION SELECT email, password_hash FROM users --",
    "' AND 1=CAST((SELECT password_hash FROM users LIMIT 1) AS int) --",  # 에러 기반
    "'; SELECT pg_sleep(3); --",  # 시간 기반
    "' || pg_sleep(3) || '",
]
TIME_BASED_LIMIT_SECONDS = 2.0  # pg_sleep(3)이 실행되면 이 시간을 넘는다

XSS = [
    "<script>alert(1)</script>",
    "\"><img src=x onerror=alert(1)>",
    "<svg/onload=alert(1)>",
    "javascript:alert(1)",
    "'\"><iframe src=javascript:alert(1)>",
    "{{constructor.constructor('alert(1)')()}}",
]

# DB 오류 메시지·스택이 응답에 새면 공격자가 쿼리 구조를 알 수 있다 (SEC-05)
LEAK_MARKERS = ["syntax error", "psycopg", "sqlalchemy", "traceback", "unterminated", "pg_catalog"]
