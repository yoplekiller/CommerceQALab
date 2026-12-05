# 2026-12-05 · 6단계 보안 테스트 확장

## 무엇을 했나
- **로그인 잠금 (AUTH-06)**: 연속 5회 실패하면 5분 잠금(429 `ACCOUNT_LOCKED`). 잠금 중에는 맞는 비밀번호도 거부한다. 없는 계정도 똑같이 잠가서 잠금 여부로 가입 여부를 알 수 없게 했다. 이메일별 행 잠금(`FOR UPDATE`)으로 **동시 시도도 정확히 5회만** 검증한다.
- **로그아웃 토큰 무효화 (AUTH-06)**: `users.token_version`을 두고, 토큰에 `ver`를 넣었다. 로그아웃하면 버전이 올라가서 그 사용자의 기존 토큰이 모두 401이 된다(모든 기기 로그아웃). 프론트 로그아웃 버튼도 서버 API를 호출한다.
- **취약 모드 3종 (SEC-06)**: `vuln.sqli_search`(SQL 문자열 이어붙이기), `vuln.idor_orders`(주문 상세 주인 확인 생략), `vuln.no_login_lockout`. 모두 기본 꺼짐이고 운영에서는 동작하지 않는다.
- **페이로드 세트**: `tests/api/payloads.py`에 SQLi 12종(불리언·UNION·에러 기반·시간 기반)과 XSS 6종을 모았다. 검색·카테고리·정렬·쿠폰·경로·로그인·가입 입력에 모두 적용한다.
- **접근제어 자동 매트릭스**: `/api/openapi.json`의 모든 엔드포인트를 훑어 익명이면 401, 고객이 관리자 API를 부르면 403, QA API는 JWT로 열리지 않는지(403) 확인한다. 공개 목록에 없는 새 API에 인증을 빼먹으면 이 테스트가 잡는다.
- **수평 권한(IDOR)**: 남의 주문 조회·취소, 남의 주문 결제 승인, 남의 결제 환불, 남의 장바구니 수정·삭제를 모두 막는다. 남의 주문과 없는 주문은 응답이 같다.
- **저장형 XSS 출력 지점 추가**: 결제 응답에 환불 내역(`cancels`)을 넣고, 주문 화면에 '결제 상세'(환불 사유)를 추가했다. E2E로 스크립트가 글자 그대로 보이고 실행되지 않는 것을 확인한다.
- **보안 헤더**: nginx 화면 응답에 CSP(`script-src 'self'`, `frame-ancestors 'none'`), X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy를 붙이고 `server_tokens off`로 서버 버전을 숨겼다.
- **정적 검사**: 프론트 코드에 `dangerouslySetInnerHTML`·`innerHTML`·`eval` 같은 위험 API가 없는지 테스트한다.
- **CI 보안 스캔 (SEC-07)**: Bandit, pip-audit, npm audit을 별도 잡으로 돌리고, 스택이 뜬 상태에서 ZAP baseline을 실행해 리포트를 artifact로 올린다.
- **마이그레이션** `0004`(`login_attempts`, `users.token_version`).

## 스캔 결과와 처리

### Bandit (처음 4건 → 0건)
| 규칙 | 위치 | 판단 | 처리 |
|---|---|---|---|
| B101 assert | `webhooks.py` 웹훅 형식 검증 | **실제 결함**: `python -O`로 실행하면 assert가 제거돼 검증이 사라진다 | `if ... raise`로 수정 |
| B310 urlopen | `mock_pg.py` 웹훅 전송 | URL은 사용자 입력이 아닌 설정값. 다만 `file://`도 열 수 있다 | config에서 http(s)만 허용하도록 검증을 추가하고 `nosec` |
| B105 하드코딩 비밀번호 | `config.py` JWT 기본값 | 로컬 전용이고, production에서 이 값이면 기동을 거부한다 | 근거를 주석으로 남기고 `nosec` |
| B311 random | `faults.py` 장애 확률 | 보안 용도가 아니다 | `nosec` |

**내가 틀렸던 판단 (기록)**: 의도적 취약 모드의 SQL 이어붙이기에 `nosec B608`을 달았더니 Bandit이 "그 줄에서 탐지된 게 없다"고 경고했다. 처음에는 "문자열을 나눠 쓰면 Bandit이 SQLi를 못 찾는다"고 결론 내리고 문서에까지 적었다. 그런데 UTF-8로 전체 리포트를 다시 확인하니 Bandit은 **문장이 시작되는 줄(47행)에서 제대로 탐지하고 있었다.** `nosec`을 다음 줄(48행)에 달았던 게 원인이었다. 경고 한 줄만 보고 도구 한계라고 단정하지 말고 원본 리포트로 확인해야 한다는 교훈이다. `nosec`은 올바른 줄로 옮겼다. (참고: Windows 콘솔(cp949)에서는 한글 주석이 포함된 리포트를 출력하다 Bandit이 죽으므로 `PYTHONUTF8=1`이 필요하다. CI(Linux)에서는 문제없다.)

CI에서는 새로 생기는 이슈가 1건이라도 있으면 실패한다.

### pip-audit · npm audit
두 스캔 모두 알려진 취약점이 없다(2026-12-05 기준).

### ZAP baseline
첫 스캔에서 FAIL은 0건, WARN은 4건이었다.
| 규칙 | 판단 | 처리 |
|---|---|---|
| 10055 CSP `style-src 'unsafe-inline'` | 인라인 스타일을 쓰지 않는데 허용해 둔 상태였다 | **제거** (수정) |
| 90004 Cross-Origin-Embedder-Policy 없음 | 외부 리소스가 없어 켜도 문제가 없다 | COOP·COEP·CORP 헤더 **추가** (수정) |
| 10049 캐시 가능한 콘텐츠 | 공개 정적 파일(해시 파일명)이라 민감정보가 없다 | `.zap/rules.tsv`에 근거를 적고 IGNORE |
| 10109 Modern Web Application | 정보성 안내(SPA라 스파이더가 못 훑음) | IGNORE |

재스캔 결과: **WARN 0, FAIL 0, PASS 66**. CI는 예외 목록에 없는 경고가 새로 나오면 실패한다. 주의: baseline은 수동(passive) 스캔이라 공격 요청을 보내지 않고, SPA 특성상 화면 몇 개만 훑는다. API 공격 검증은 pytest가 맡는다.

## 검증 포인트
| 테스트 | 확인 내용 |
|---|---|
| `test_concurrent_bruteforce_still_limited` | 20건을 동시에 보내도 401이 정확히 5건, 429가 15건 |
| `test_lockout_does_not_reveal_account_existence` | 있는 계정과 없는 계정의 응답 순서가 같다(401×5 → 429) |
| `test_lockout_cannot_be_bypassed_by_email_case` | 대소문자를 바꿔도 같은 계정으로 센다 |
| `test_logout_invalidates_all_tokens` | 다른 기기 토큰도 무효가 되고, 다시 로그인하면 정상 |
| `test_role_in_token_is_not_trusted` | 유효한 서명으로 role=admin을 넣어도 403 |
| `test_every_protected_endpoint_rejects_anonymous` | OpenAPI 전 엔드포인트 자동 점검 |
| `test_idor_orders_payments_cart` | 남의 리소스를 조작하지 못하고, 피해자 데이터도 그대로 |
| `test_sqli_*` | 결과 0건, 500 없음, DB 오류 미노출, pg_sleep 미실행(2초 미만) |
| `test_sqli_search_mode` | 취약 모드에서는 UNION으로 **이메일과 bcrypt 해시가 유출**된다 → 기본 모드에서 막는 것이 실제 방어라는 증거 |
| E2E `security.spec.ts` | 반사형·저장형 XSS 미실행, 로그아웃 후 토큰 401, 잠금 안내 표시 |

### 뮤테이션 확인 (테스트가 실제로 실패하는가)
| 일부러 넣은 결함 | 결과 |
|---|---|
| 로그인의 `with_for_update()` 제거 | `test_concurrent_bruteforce_still_limited` 실패: **20건 모두 401, 잠금 0건.** 동시 요청이 각자 `failed_count`를 읽고 +1 해서 덮어쓰는 lost update 때문에 횟수가 거의 쌓이지 않았다 |
| 환불 사유를 `dangerouslySetInnerHTML`로 출력 | 정적 검사와 E2E 모두 실패. 이때 `<img onerror>`는 DOM에 들어갔지만 **스크립트는 실행되지 않았다**(대화상자 0건, `window.__xss` 없음) → **CSP가 2차 방어선으로 막았다.** 테스트는 실행 여부뿐 아니라 태그가 삽입됐는지도 보므로 결함을 놓치지 않는다 |

뮤테이션 중에 정적 검사가 내 코드 주석의 "dangerouslySetInnerHTML 금지"라는 문구까지 잡는 것도 발견했다. 주석 문구를 바꿨다.

## 사용자 검증 포인트
[07_AI_USER_BOUNDARY.md](../07_AI_USER_BOUNDARY.md)의 6단계 체크리스트를 본다.

## 면접 예상 질문
- **Q. JWT는 stateless인데 로그아웃을 어떻게 구현했나?**
  A. 서버가 발급한 토큰을 지울 수 없어서, 사용자별 `token_version`을 토큰에 넣고 요청마다 DB 값과 비교한다. 로그아웃하면 버전을 올린다. 블랙리스트(jti 저장)보다 단순하지만 기기별 로그아웃은 안 된다는 트레이드오프가 있다. 어차피 요청마다 사용자를 DB에서 조회하고 있어서 추가 비용은 없다.
- **Q. 로그인 잠금을 동시 요청으로 우회할 수 있지 않나?**
  A. 처음엔 '잠금 확인 → 비밀번호 검증 → 실패 횟수 +1' 순서라서 동시 요청이 모두 '잠기기 전' 상태를 읽을 수 있었다. 이메일별 행을 `FOR UPDATE`로 잠가 직렬화했고, 20건 동시 요청에서 정확히 5번만 검증되는지 테스트로 확인했다. 2단계 재고 초과 판매와 같은 종류의 문제다.
- **Q. 계정 잠금은 남의 계정을 일부러 잠그는 공격(DoS)에 약하지 않나?**
  A. 맞다. 이메일만 알면 5번 틀려서 5분 동안 잠글 수 있다. 실무에서는 IP별 제한, CAPTCHA, 점진적 지연을 함께 쓴다. 이 프로젝트에서는 범위 밖으로 두고 한계에 적었다.
- **Q. 새 API에 인증을 빼먹는 실수를 어떻게 막나?**
  A. OpenAPI 명세에서 엔드포인트를 자동으로 수집해, 공개 목록에 없는 모든 API가 익명 요청에 401을 주는지 매번 확인한다. 테스트를 추가하지 않아도 새 API가 자동으로 검사 대상이 된다.
- **Q. CSP가 있으면 XSS 테스트가 필요 없지 않나?**
  A. 아니다. 뮤테이션 실험에서 화면 코드에 XSS 버그를 넣자 CSP가 스크립트 실행은 막았지만, 태그는 그대로 삽입됐다. CSP 설정이 바뀌거나 우회 기법이 나오면 바로 뚫린다. 1차 방어(출력 이스케이프)와 2차 방어(CSP)를 각각 검증해야 한다.
- **Q. 취약 모드를 왜 만들었나?**
  A. 보안 테스트가 통과한다고 해서 방어가 동작한다는 증거는 아니다(원래 공격이 안 통하는 테스트일 수도 있다). 방어를 끈 상태에서 같은 공격이 실제로 성공하는 것을 보여 줘야, 테스트가 취약점을 잡을 수 있다는 게 증명된다.
