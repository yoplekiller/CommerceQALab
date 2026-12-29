"""보안 이벤트 구조 v2 (8단계 8-1 → 8-2에서 source·category·rule_id 추가).

category는 이벤트의 종류다. 공격 통계는 attack만 센다(정상 행동·중복 클릭이 섞이지 않게).
  attack     규칙이 공격으로 의심한 요청      audit  기록만 하는 일(로그인 실패 1건, 중복 결제 요청, 취약 모드 변경)
  integrity  주문·결제·재고가 어긋난 결과
source는 누가 기록했는가다. 앱은 자기가 놓친 공격을 알 수 없으므로 missed는 검증 도구(verifier)만 적을 수 있다.

네 가지를 따로 기록한다 — 하나를 보고 다른 것을 추측하지 않는다.
  attempt    공격 의도가 있었는가      suspected | confirmed | none | unknown
  detection  앱의 규칙이 알아챘는가    detected | missed | unknown
  block      요청을 막았는가           blocked | not_blocked | unknown
  result     공격 목적이 이뤄졌는가    succeeded | failed | unverified | not_applicable(공격 이벤트가 아님)

result를 succeeded/failed로 적으려면 증거(Evidence)가 있어야 한다. 증거는 실제 응답 내용·DB 상태·정합성 검사·PG 기록뿐이고,
HTTP 상태코드와 취약 모드 여부는 증거로 받지 않는다(참고 정보인 context에만 넣을 수 있다).
공격 요청을 처리하는 시점에는 보통 unverified로 남기고, 확인한 쪽이 subject_request_id로 그 요청을 가리키는 판정 이벤트를 따로 남긴다.
"""
import logging
import re
import uuid
from dataclasses import dataclass, field
from enum import StrEnum

log = logging.getLogger("app.security")
SCHEMA_VERSION = 2


class Source(StrEnum):
    APP = "app"
    VERIFIER = "verifier"


class Category(StrEnum):
    ATTACK = "attack"
    AUDIT = "audit"
    INTEGRITY = "integrity"


class Attempt(StrEnum):
    SUSPECTED = "suspected"
    CONFIRMED = "confirmed"
    NONE = "none"
    UNKNOWN = "unknown"


class Detection(StrEnum):
    DETECTED = "detected"
    MISSED = "missed"
    UNKNOWN = "unknown"


class Block(StrEnum):
    BLOCKED = "blocked"
    NOT_BLOCKED = "not_blocked"
    UNKNOWN = "unknown"


class Result(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNVERIFIED = "unverified"
    NOT_APPLICABLE = "not_applicable"


class Severity(StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class EvidenceKind(StrEnum):
    RESPONSE_DATA = "response_data"  # 응답 본문에 실제로 들어 있던 내용 (상태코드 아님)
    DB_STATE = "db_state"
    INTEGRITY_CHECK = "integrity_check"
    PG_RECORD = "pg_record"


_SLUG = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_REF = re.compile(r"(?:acct|pay)_[0-9a-f]{32}")
_REQUEST_ID = re.compile(r"[0-9a-f]{32}")
CONTEXT_KEYS = {"http_status", "vuln_mode", "attempt_count", "window_seconds", "injected_fault", "enabled", "issue_count"}


def _slug(name: str, value) -> None:
    if not isinstance(value, str) or not _SLUG.fullmatch(value):
        raise ValueError(f"{name}은 코드에 정해 둔 짧은 식별자여야 합니다")  # 값은 메시지에 넣지 않는다


def _scalar(name: str, value) -> None:
    if value is not None and not isinstance(value, (bool, int)):
        raise ValueError(f"{name}은 숫자·참거짓만 허용합니다")


@dataclass(frozen=True)
class Evidence:
    """무엇을(check) 확인해 어떤 값(observed)을 봤고 어느 결론을 뒷받침하는가. 원문이 새지 않게 observed는 숫자·참거짓만 받는다."""
    kind: EvidenceKind
    check: str
    supports: Result
    observed: bool | int | None = None

    def __post_init__(self):
        object.__setattr__(self, "kind", EvidenceKind(self.kind))
        object.__setattr__(self, "supports", Result(self.supports))
        _slug("check", self.check)
        _scalar("observed", self.observed)
        if self.supports not in (Result.SUCCEEDED, Result.FAILED):
            raise ValueError("증거는 succeeded 또는 failed를 뒷받침해야 합니다")


@dataclass(frozen=True)
class SecurityEvent:
    event_type: str  # 예: auth.login_failed
    category: Category
    source: Source = Source.APP
    rule_id: str | None = None  # 알아챈 규칙의 이름. detected이면 필수
    severity: Severity = Severity.INFO
    attempt: Attempt = Attempt.UNKNOWN
    detection: Detection = Detection.UNKNOWN
    block: Block = Block.UNKNOWN
    result: Result | None = None  # 비우면 attack은 unverified, 나머지는 not_applicable
    reason: str | None = None  # 예: amount_mismatch
    user_id: int | None = None
    account_ref: str | None = None  # log_safety.account_ref()
    target_type: str | None = None  # 예: order
    target_id: int | None = None  # DB의 숫자 id
    payment_ref: str | None = None  # log_safety.payment_ref()
    subject_request_id: str | None = None  # 판정 이벤트일 때, 판정 대상 요청의 ID
    evidence: tuple[Evidence, ...] = ()
    context: dict = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "category", Category(self.category))
        if self.result is None:
            default = Result.UNVERIFIED if self.category is Category.ATTACK else Result.NOT_APPLICABLE
            object.__setattr__(self, "result", default)
        for name, enum in (("source", Source), ("severity", Severity), ("attempt", Attempt), ("detection", Detection),
                           ("block", Block), ("result", Result)):
            object.__setattr__(self, name, enum(getattr(self, name)))
        object.__setattr__(self, "evidence", tuple(self.evidence))
        _slug("event_type", self.event_type)
        for name in ("reason", "target_type", "rule_id"):
            if getattr(self, name) is not None:
                _slug(name, getattr(self, name))
        for name in ("user_id", "target_id"):
            _scalar(name, getattr(self, name))
        for name in ("account_ref", "payment_ref"):  # 원문(이메일·결제 키)을 그대로 넘기는 실수를 막는다
            value = getattr(self, name)
            if value is not None and not (isinstance(value, str) and _REF.fullmatch(value)):
                raise ValueError(f"{name}에는 가명 처리한 값만 넣을 수 있습니다")
        rid = self.subject_request_id
        if rid is not None and not (isinstance(rid, str) and _REQUEST_ID.fullmatch(rid)):
            raise ValueError("subject_request_id 형식이 올바르지 않습니다")
        if set(self.context) - CONTEXT_KEYS:
            raise ValueError("context에 허용하지 않은 항목이 있습니다")
        for name, value in self.context.items():
            _scalar(name, value)
        if self.detection is Detection.DETECTED and self.rule_id is None:
            raise ValueError("detected에는 rule_id가 필요합니다")
        if self.detection is Detection.MISSED and self.source is not Source.VERIFIER:
            raise ValueError("missed는 검증 도구만 기록할 수 있습니다")
        if (self.category is Category.ATTACK) == (self.result is Result.NOT_APPLICABLE):
            raise ValueError("공격 이벤트가 아닐 때만 result가 not_applicable입니다")
        self._check_result()

    def _check_result(self) -> None:
        if not all(isinstance(e, Evidence) for e in self.evidence):
            raise ValueError("evidence에는 Evidence만 넣을 수 있습니다")
        supported = {e.supports for e in self.evidence}
        if self.result in (Result.SUCCEEDED, Result.FAILED) and supported != {self.result}:
            raise ValueError("result는 같은 결론의 증거가 있고 반대 증거가 없을 때만 확정할 수 있습니다")

    def to_dict(self) -> dict:
        return {
            "log_type": "security_event", "schema_version": SCHEMA_VERSION, "event_id": uuid.uuid4().hex,
            "event_type": self.event_type, "category": self.category.value, "source": self.source.value,
            "rule_id": self.rule_id, "severity": self.severity.value,
            "attempt": self.attempt.value, "detection": self.detection.value,
            "block": self.block.value, "result": self.result.value,
            "reason": self.reason, "user_id": self.user_id, "account_ref": self.account_ref,
            "target_type": self.target_type, "target_id": self.target_id, "payment_ref": self.payment_ref,
            "subject_request_id": self.subject_request_id,
            "evidence": [{"kind": e.kind.value, "check": e.check, "supports": e.supports.value, "observed": e.observed}
                         for e in self.evidence],
            "context": dict(self.context),
        }


def record(event_type: str, category: str, **fields) -> str | None:
    """이벤트를 기록하고 event_id를 돌려준다. 이벤트를 잘못 만들어도 요청 처리는 실패시키지 않는다(오류 로그만 남긴다)."""
    try:
        event = SecurityEvent(event_type, category, **fields).to_dict()
        log.info("security_event", extra={"structured": event})
        return event["event_id"]
    except Exception as e:
        log.error("invalid security event dropped", exc_info=e)
        return None


def detected_attack(event_type: str, rule_id: str, *, blocked: bool, **fields) -> str | None:
    """규칙이 공격으로 의심한 요청. 성공 여부는 앱이 판단하지 않는다(unverified) — 증거를 본 검증 도구가 따로 남긴다."""
    return record(event_type, "attack", rule_id=rule_id, detection="detected", block="blocked" if blocked else "not_blocked",
                  **{"attempt": "suspected", "severity": "medium", **fields})


def audit(event_type: str, **fields) -> str | None:
    """기록만 하는 일. 의도를 알 수 없으므로 공격으로 세지 않는다."""
    return record(event_type, "audit", **fields)
