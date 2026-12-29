"""탐지 규칙 (8단계 8-2). 기록만 하고 요청 처리·응답은 바꾸지 않는다."""
import re
import time
from collections import OrderedDict, deque
from threading import Lock

# ── SQL Injection 의심 입력 ──
# 원문은 로그에 남기지 않고 규칙 이름만 남긴다. 먼저 맞은 규칙 하나를 쓴다.
_SQLI_RULES = [
    ("sqli.time_delay", re.compile(r"\bpg_sleep\s*\(", re.I)),
    ("sqli.union_select", re.compile(r"\bunion\s+(?:all\s+|distinct\s+)?select\b", re.I)),
    ("sqli.stacked_query", re.compile(r";\s*(?:select|insert|update|delete|drop|alter|create|truncate)\b", re.I)),
    ("sqli.boolean_condition", re.compile(r"""['"][\s)]*\b(?:or|and)\b.{0,40}?(?:[=<>]|\blike\b|\bis\b)""", re.I | re.S)),
    ("sqli.comment_terminator", re.compile(r"""['"].{0,100}?(?:--|/\*)""", re.S)),
]
_SQL_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_MAX_INPUT = 200


def sqli_rule(value: str | None) -> str | None:
    """의심되면 규칙 이름, 아니면 None. 정해진 모양만 알아본다 — 우회한 공격은 놓칠 수 있다(미탐지는 검증 도구가 센다)."""
    if not value:
        return None
    text = _SQL_COMMENT.sub(" ", value[:_MAX_INPUT])  # UNION/**/SELECT 처럼 주석으로 띄어쓰기를 대신한 경우
    return next((name for name, pattern in _SQLI_RULES if pattern.search(text)), None)


# ── 로그인 이상: 같은 계정 직전 60초 5회 이상 실패 ──
class FailureWindow:
    """메모리에서만 센다 → 재시작하면 초기화되고 프로세스마다 따로다(단일 프로세스 전제). 잠금 정책(DB)과는 무관하다.
    5회에 도달할 때 한 번만 알리고, 60초 안의 실패가 5회 아래로 내려갔다가 다시 도달하면 새로 알린다."""

    def __init__(self, threshold: int = 5, window_seconds: int = 60, max_accounts: int = 10_000, clock=time.monotonic):
        self.threshold, self.window_seconds, self.max_accounts, self._clock = threshold, window_seconds, max_accounts, clock
        # 최근 threshold개만 있으면 '5회 이상인가'를 알 수 있다 → 무한 시도에도 메모리가 늘지 않는다
        self._failures: OrderedDict[str, tuple[deque, list]] = OrderedDict()
        self._lock = Lock()

    def add(self, account_ref: str) -> bool:
        """실패 1건을 더한다. 이번 실패로 새로 임계값에 도달했으면 True."""
        with self._lock:
            now = self._clock()
            times, alerted = self._failures.setdefault(account_ref, (deque(maxlen=self.threshold), [False]))
            self._failures.move_to_end(account_ref)
            while times and now - times[0] >= self.window_seconds:
                times.popleft()
            if len(times) < self.threshold:
                alerted[0] = False
            times.append(now)
            reached = len(times) >= self.threshold and not alerted[0]
            if reached:
                alerted[0] = True
            while len(self._failures) > self.max_accounts:  # 가장 오래 조용했던 계정부터 버린다
                self._failures.popitem(last=False)
            return reached


login_failures = FailureWindow()
