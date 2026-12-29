# 2026-12-29 · 검증 도구가 "관측 장애"를 "미탐지"로 오보고하던 문제 수정

외부 리뷰(GPT, 저장소 비접근)를 받은 뒤 **검증 도구(`scripts/verify_security_events.py`) 자체를 검증 대상으로 삼아** 재검토했다. 대부분의 지적은 기존 구현에서 이미 막혀 있었고(아래 "이미 해결된 것들"), **진짜 공백 1건**을 찾아 고쳤다. 앱 코드·API 응답·잠금 정책은 바꾸지 않았다. 용어는 [docs/SECURITY_GLOSSARY.md](../SECURITY_GLOSSARY.md) 참고.

## 발견
검증 도구는 "공격을 보냈는데 앱이 이벤트를 안 남겼다"를 **미탐지(missed)** 로 기록한다. 그런데 이벤트가 안 남은 이유가 두 가지인데 구분하지 못했다.
1. 앱이 **공격을 못 알아챘다** (진짜 미탐지 — 탐지 규칙의 문제)
2. 앱은 기록하려 했으나 **이벤트 생성이 실패(드롭)** 했거나 요청이 **500**으로 끝났다 (관측 장애 — 모니터링의 문제)

두 번째인데 "미탐지"라고 적으면, 포트폴리오에 **"앱이 공격을 놓쳤다"는 거짓 신호**가 남는다. 보안 검증 도구가 스스로 틀린 결론을 내는 셈 — False PASS의 반대편(거짓 FAIL/오귀인).

## 영향도
- **심각도: 중간.** 서비스 취약점은 아니다(모니터링 측정의 신뢰성 문제). 단, 보안 QA 결과물의 **핵심 가치가 "판정의 정직함"** 이라 방치하면 포트폴리오 신뢰도에 직접 타격.
- 단위 테스트 픽스처(`test_detection.py`)는 드롭을 잡고 있었으나, **실제 스택을 상대하는 라이브 검증 도구의 `judge`/`main`은 드롭 로그 줄을 보지 않았다.**

## 재현
`backend/tests/test_verify_events.py`에 재현 테스트 추가:
- `test_dropped_event_is_inconclusive_not_missed`: 접근 로그는 있으나 이벤트 자리에 앱의 드롭 로그(`"invalid security event dropped"`)만 있는 로그를 `judge`에 넣음 → **수정 전이라면 "미탐지"로 FAIL + `missed` 판정 이벤트 생성.**
- `test_server_error_on_measured_request_is_inconclusive`: 측정 요청의 접근 로그 `error: true`(500) → 보안 경로가 끝까지 돌았는지 믿을 수 없음.

## 수정 (최소 범위, 검증 도구만)
- `monitoring_failures(ids, entries)` 추가: 측정한 요청의 request_id 중 **이벤트 드롭 로그** 또는 **접근 로그 500**이 있는 것을 찾는다.
- `judge`에 `inconclusive` 추가 — 관측 장애가 있으면 PASS/FAIL 대신 **INCONCLUSIVE**.
- `verdict_event`는 inconclusive 시 판정 이벤트를 **만들지 않는다**(거짓 `missed` 방지) → 탐지/미탐지 통계에서 제외.
- `main`: INCONCLUSIVE 상태 표기 + 종료 코드 **2**(판정 불가. 수집 실패와 같은 등급).

## 재발방지 테스트
- 위 재현 테스트 2건이 회귀 테스트로 남음.
- `test_healthy_run_is_not_inconclusive`: 정상 관측은 INCONCLUSIVE가 **아님**을 고정(거짓 INCONCLUSIVE 방지).
- 드롭 로그 줄의 실제 형식은 `test_detection.py`가 실제 포맷터로 검증 중 → 재현이 실측과 연결됨.

## 검증 결과
| 실행 | 결과 |
|---|---|
| backend 단위 | **282 passed** (verify 테스트 9→12) |
| 라이브 검증 도구(건강한 스택) | 19 시나리오 PASS, **INCONCLUSIVE 0**, 종료 0 (거짓 INCONCLUSIVE 없음) |
| API 통합 | 470 passed / 3 skip / 1 fail(환경: 컨테이너-호스트 시계 ±1초, 테스트 자체 `jwt.decode` leeway=0. 앱은 leeway 30이라 무관. 커밋 44de156 당시 471 pass 대비 비회귀) |

## 이미 해결돼 있던 것들 (외부 리뷰 지적 중 중복 구현 안 함)
- **False PASS 방지**: 정상→공격 오탐, 결과 불일치, 증거 엇갈림 → `test_false_positive_and_wrong_result_fail` 등에서 이미 FAIL 처리.
- **수집 실패 구분**: 접근 로그 없으면 종료 2 (`test_main_does_not_judge_when_collection_fails`).
- **로그인 집계**: 60초 경계값·동시성(200스레드→1)·재무장·계정 정규화·429 미집계 → `test_detection.py` / `auth.py:59-77`.
- **민감정보 누출**: `scripts/check_log_leaks.py`가 15+ 통로(헤더·쿠키·토큰·웹훅·로그인·에러 SQLi)로 검사, 과거 실측 누출 0/59(PostgreSQL 자체 로그 1건은 알려진 한계, 8-3).

## 측정만 하고 규칙은 안 바꾼 것 (P1, 승인 대기)
- **SQLi 탐지 holdout 측정**: 튜닝셋(10/14)과 분리된 독립 표본으로 **악성 탐지 10/15, 양성 오탐 0/15**. 미탐 유형 = 따옴표 없는 숫자 컨텍스트(`1 OR 1=1`), MySQL `#` 주석, 문자열 연결 서브쿼리.
- 규칙을 더 붙이면 **그 holdout에 과적합**될 위험이 크고, 진짜 방어는 파라미터 바인딩(이미 적용)이라 **규칙은 그대로 뒀다.** 강화 여부는 별도 결정.

## 한계 (정직하게)
- INCONCLUSIVE는 "이벤트 드롭 / 500"이라는 **명확한 관측 장애**에만 붙인다. 증거가 애매한 경우(result=unverified)는 여전히 FAIL로 둔다 — 애매함을 통과로 바꾸지 않으려는 보수적 선택.
- 단일 워커 전제, 외부 로그 수집(Loki) 미구현 → 8-3.
