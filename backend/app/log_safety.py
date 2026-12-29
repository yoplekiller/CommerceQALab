"""로그에 민감정보가 남지 않게 하는 도구 (8단계 8-1).

원칙: 1차 방어는 '애초에 넣지 않는 것'이다(쿼리·본문·예외 메시지는 기록하지 않고, 식별자는 가명으로 바꾼다).
여기의 redact()는 실수로 섞인 값을 지우는 2차 방어일 뿐, 모든 비밀값을 알아볼 수 있는 것은 아니다.
"""
import hashlib
import hmac
import re
import secrets

from .config import settings

REDACTED = "[REDACTED]"
MAX_TEXT = 2000

# LOG_HMAC_KEY가 없으면 프로세스마다 무작위 키를 쓴다. 공개된 기본값을 두면 이메일 목록을 대입해 원래 값을 찾을 수 있다.
_key = settings.log_hmac_key.encode() or secrets.token_bytes(32)

_SENSITIVE_NAME = (r"[\w-]*(?:password|passwd|pwd|token|secret|authorization|cookie|signature|api[_-]?key|"
                   r"payment[_-]?key|idempotency[_-]?key|security[_-]?key|client[_-]?key|hash)[\w-]*")
_PATTERNS = [
    re.compile(r"\$2[abxy]?\$\d{2}\$[./A-Za-z0-9]*"),  # bcrypt (잘린 해시 포함)
    re.compile(r"\beyJ[\w-]+(?:\.[\w-]*){1,2}"),  # JWT
    re.compile(r"(?i)\b(?:bearer|basic)\s+[\w.~+/=-]+"),
    re.compile(r"\b(?:mock|mocktx|tgen|tviva)_?[\w-]{8,}"),  # Mock PG·토스 결제 키
    re.compile(r"\b(?:test|live)_g?[cs]k_\w+"),  # 토스 API 키
    re.compile(r"(?i)(?<![\w.+%-])[\w.+%-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+"),  # 이메일
]
# 전화번호·카드번호 (8-2). 이 앱에는 전용 입력칸이 없지만 환불 사유 같은 자유 입력에 섞일 수 있다.
# 이름·주소는 정해진 형식이 없어 넣지 않는다 → 1차 방어(본문을 기록하지 않음)로 막는다.
# 주문번호(ORD-날짜-16진수)·요청 ID 안의 숫자열은 지우지 않도록 앞뒤가 영문·숫자·하이픈이면 제외한다. 한글 조사는 붙어도 된다.
_PHONE = re.compile(r"(?<![0-9A-Za-z-])(?:(?:\+82[-. ]?0?|0)1[016789][-. ]?[0-9]{3,4}[-. ]?[0-9]{4}"
                    r"|0(?:2|[3-6][0-9]|70)[-. ][0-9]{3,4}[-. ][0-9]{4})(?![0-9A-Za-z])")
_CARD = re.compile(r"(?<![0-9A-Za-z-])[2-9](?:[ -]?[0-9]){12,18}(?![0-9A-Za-z])")  # 1로 시작하면 시각(ms) 값과 헷갈린다


def _is_card(digits: str) -> bool:
    """Luhn 검사: 아무 긴 숫자나 지우지 않게 한다."""
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


# 앞의 (?<!...)는 긴 문자열에서 모든 위치를 다시 시도하지 않게 한다(정규식 지연 공격 방지).
# password=..., "token": "...", 'secret': '...' 처럼 이름으로 드러나는 값. 따옴표 안은 통째로, 아니면 구분자 전까지 지운다.
_NAMED = re.compile(rf"""(?ix) (?P<name>(?<![\w-])["']?{_SENSITIVE_NAME}["']?\s*[=:]\s*)
                         (?: "(?:\\.|[^"\\])*"? | '(?:\\.|[^'\\])*'? | [^\s,;&)}}\]]+ )""")


def _configured_secrets() -> list[str]:
    values = (settings.jwt_secret, settings.qa_token, settings.log_hmac_key, settings.mock_pg_webhook_secret,
              settings.toss_client_key, settings.toss_secret_key, settings.toss_security_key)
    return sorted((v for v in values if len(v) >= 8), key=len, reverse=True)


def redact(value: object) -> str:
    """알려진 비밀값 형식을 지우고 길이를 제한한다. 줄바꿈·제어문자는 JSON 인코딩이 처리한다."""
    text = str(value)
    truncated = len(text) > MAX_TEXT
    if truncated:  # 먼저 자른다(긴 입력으로 처리 시간을 늘리지 못하게). 잘린 자리의 비밀값 조각은 마지막 단어째 버린다
        text = " ".join(text[:MAX_TEXT].rsplit(None, 1)[:-1])
    text = text.encode("utf-8", "replace").decode("utf-8")  # 짝 없는 서로게이트 → '?'
    for secret in _configured_secrets():
        text = text.replace(secret, REDACTED)
    # Bearer 뒤의 값을 먼저 지워야 'Authorization: Bearer xxx'에서 xxx가 남지 않는다
    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)
    text = _PHONE.sub(REDACTED, text)
    text = _CARD.sub(lambda m: REDACTED if _is_card(re.sub("[ -]", "", m[0])) else m[0], text)
    text = _NAMED.sub(lambda m: m["name"] + REDACTED, text)
    return text + "...[truncated]" if truncated else text


def pseudonym(value: str, kind: str) -> str:
    """원문 대신 쓰는 가명. 같은 값은 같은 가명이라 추적할 수 있지만 키 없이는 원문을 추측해 확인할 수 없다.
    kind를 함께 해시해 이메일과 결제 키가 우연히 같은 값이어도 서로 연결되지 않는다."""
    digest = hmac.new(_key, f"{kind}\0{value}".encode("utf-8", "replace"), hashlib.sha256).hexdigest()
    return f"{kind}_{digest[:32]}"


def account_ref(email: str) -> str:
    """로그인과 같은 규칙(소문자)으로 맞춰, 대소문자를 바꾼 시도도 같은 계정으로 묶는다."""
    return pseudonym(email.strip().lower(), "acct")


def payment_ref(payment_key: str) -> str:
    return pseudonym(payment_key, "pay")
