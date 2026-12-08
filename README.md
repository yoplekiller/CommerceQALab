# Commerce QA Lab

결제·주문·재고·API·데이터 정합성·장애 대응·보안 테스트를 **직접 재현하고 검증**하기 위한 개인용 커머스 QA 플랫폼입니다.
쇼핑몰 기능은 테스트 대상으로만 존재하고, 핵심은 **장애 주입과 검증 자동화**입니다.

> 현재 단계: **전 단계 완료** (**토스페이먼츠 Sandbox 실결제·부분/전체 취소** · 주문·재고 → Mock PG 결제·취소·멱등성 → 장애 주입·웹훅·대사 → **보안: 로그인 잠금·로그아웃 무효화, 접근제어 자동 매트릭스, SQLi/XSS 페이로드, 보안 헤더, CI 보안 스캔** → **연동: QA 셋업 API, CommerceQAToolkit·DefectLens·AutoTC 연결, 요구사항 추적표**) [로드맵](docs/06_ROADMAP.md)

## 아키텍처

```mermaid
flowchart LR
  B[브라우저 React+TS] --> W[nginx web :3000] -->|/api| A[FastAPI api :8000] --> D[(PostgreSQL :5433)]
  PT[pytest API 테스트] --> A
  PW[Playwright UI 테스트] --> W
  A --> M[MockPG]
  A --> T[토스페이먼츠 Sandbox]
```

| 구분 | 기술 |
|---|---|
| Frontend | React 19 + TypeScript + Vite (nginx로 서빙, `/api` 프록시) |
| Backend | FastAPI, SQLAlchemy 2, Alembic, Pydantic 2, JWT(PyJWT), bcrypt |
| DB | PostgreSQL 16 |
| 인프라 | Docker Compose |
| 테스트 | Pytest + Requests (API), Playwright (UI), Allure 리포트 |
| CI | GitHub Actions |

자세한 설계: [요구사항](docs/01_REQUIREMENTS.md) · [아키텍처](docs/02_ARCHITECTURE.md) · [ERD](docs/03_ERD.md) · [상태 전이도](docs/04_STATE_MACHINE.md) · [API 명세](docs/05_API_SPEC.md) · [로드맵](docs/06_ROADMAP.md) · [AI/사용자 역할 구분](docs/07_AI_USER_BOUNDARY.md) · **[동작 설명](docs/08_HOW_IT_WORKS.md)**

## 실행

```bash
cp .env.example .env          # 선택 (기본값으로도 실행됨)
docker compose up -d --build --wait
```

| 주소 | 내용 |
|---|---|
| http://localhost:3000 | 웹 화면 |
| http://localhost:8000/api/docs | Swagger |
| http://localhost:8000/api/health | 헬스체크 |

시드 계정: `user1@example.com` / `User1234`, `admin@example.com` / `Admin1234` (로컬 전용)
시드 쿠폰: `WELCOME5000`, `PCT10`, `EXPIRED1000`, `LIMITED1`

장애 주입: `admin@example.com`으로 로그인 → **QA 관리자** 메뉴에서 켜고 끄기 (또는 `PUT /api/qa/faults/{key}`)

데이터 초기화:
```bash
curl -X POST localhost:8000/api/qa/reset -H "X-QA-Token: local-qa-token"
```

## 테스트

```bash
# API 테스트 (스택이 떠 있어야 함)
python -m venv .venv && .venv/Scripts/pip install -r tests/requirements.txt   # macOS/Linux: .venv/bin/pip
.venv/Scripts/python -m pytest --alluredir=allure-results

# UI 테스트
cd tests/e2e && npm ci && npx playwright install chromium && npx playwright test

# Allure 리포트 (Allure CLI 필요)
allure serve allure-results
```

| 스위트 | 개수 | 내용 |
|---|---|---|
| API | 461 | 1단계 72 · 2단계 108(전이표 64칸, 쿠폰, 주문, **재고 동시성**) · 3단계 30(**금액 변조**, 멱등성, 전체·부분 취소, 동시성) · 5단계 39(HTTP 오류 5종·지연·타임아웃, 파라미터 검증, **망취소**, 웹훅 복구, **웹훅 누락→대사**, 고아 승인 자동 환불, 상태 불일치 감지·복구, **취약 모드로 이중 청구·초과 판매 재현 → 정합성 검사가 잡음**, 웹훅 서명, 시계 오차) · 6단계 176(**OpenAPI 전 엔드포인트 접근제어 자동 점검**, IDOR, SQLi 12종×7개 입력(시간 기반 포함), XSS 반사·저장, **동시 무차별 대입에도 정확히 5회만 검증**, 로그아웃 토큰 폐기, 토큰 role 불신, **취약 모드로 UNION 해시 유출·IDOR·무차별 대입 재현**, 보안 헤더, 위험 API 정적 검사) · 4단계 11(**실제 토스 Sandbox 호출** — 토스 거절 코드 실측, 금액 변조는 토스 호출 전 차단, 시크릿 키 미노출, 토스 웹훅 본문 불신·중복·위조 서명) · 7단계 25(QA 셋업 API 13 — 실제 주문·결제 경로 통과·정합성 유지·쿠폰 규칙 적용·운영 환경 404, 새 엔드포인트가 접근제어 매트릭스에 자동 편입 12) — `-m security`로 보안만 220개 |
| UI | 19 | 로그인, 검색·필터·정렬, 장바구니, 품절, 쿠폰, 주문 취소, 결제→환불, 카드 거절→재결제, **관리자 장애 주입→고객 화면 오류→해제 복구**, 파라미터 오류, 정합성 표시, 고객에게 관리자 메뉴 숨김, **XSS 미실행(반사·저장형)**, 로그아웃 후 토큰 폐기, 로그인 잠금 안내, **장애 화면 정상/결함 스크린샷 + 결함 티켓을 DefectLens 입력으로 내보내기** |
| 보안 스캔 | CI | Bandit 0건(예외 5건 근거 기록) · pip-audit / npm audit 0건 · ZAP baseline WARN 0 / PASS 66 (`.zap/rules.tsv`에 예외 근거) |

테스트 이름과 `@pytest.mark.req("CART-03")` 마커로 요구사항 ID를 추적하고, Allure에 `requirement` 라벨로 남깁니다. 요구사항별 테스트 수는 [추적표](docs/TRACEABILITY.md)(`traceability.py matrix`로 생성)에 있습니다.

## 토스페이먼츠 Sandbox (4단계)

실제 PG 연동은 토스 **테스트 키**로 한다(돈이 오가지 않음). 장애 재현은 Mock PG, 실제 연동 검증은 토스로 역할을 나눴다. 두 PG는 같은 인터페이스(`payments/base.py`)를 쓰고, 기존 결제는 결제키로 어느 PG인지 골라 취소·대사한다.

```bash
# .env (커밋 금지) — 개발자센터 'API 개별 연동 키'
TOSS_CLIENT_KEY=test_ck_...
TOSS_SECRET_KEY=test_sk_...
TOSS_SECURITY_KEY=...   # 웹훅 서명 검증용 보안 키
docker compose up -d --build   # 주문내역에 "토스 결제(Sandbox)" 버튼이 생김
```

브라우저 실결제 1회 결과(2026-12-07): 현대카드 21,000원 승인 → 5,000원 부분 취소 → 잔액 초과 취소는 서버가 토스 호출 전 차단 → 나머지 16,000원 취소. 우리 DB와 토스 조회 결과가 단계마다 일치했고 대사로 고칠 것 0건.
실측으로 알게 된 것: 문서에 없던 거절 코드(`NOT_FOUND_PAYMENT_SESSION`), 잔액 0이어도 토스 상태는 `PARTIAL_CANCELED`(Mock과 다름 → 대사를 상태 이름이 아닌 금액으로 비교해야 하는 이유), 6단계 보안 헤더(COEP)가 결제 SDK를 막는 문제. 상세 [변경 기록](docs/changes/2026-12-07_phase4_toss-sandbox.md).

## 연동 (7단계)

| 도구 | 연결 방법 | 결과 |
|---|---|---|
| CommerceQAToolkit | Toolkit 코드를 고치지 않고 `integrations/commerce-qa-toolkit/` target 설정 + Lab의 QA 셋업 API(`X-QA-Token`) | 데모로 회원·쿠폰·주문·결제·환불 자동 생성, 정합성 검사 통과 |
| DefectLens | E2E가 장애 화면 정상/결함 스크린샷 + 무시 영역 meta.json + 티켓 본문을 `exports/defectlens/`에 저장 | 티켓 본문은 DefectLens 파서(parseTicket)로 칸이 채워지는 것 확인. 비교 모드 육안 확인은 사용자 몫 |
| AutoTC | `traceability.py spec`으로 ID 붙은 기획서 생성 → AutoTC 실행 → `compare`로 AutoTC REQ-N을 원래 ID로 되돌려 기존 자동 테스트와 비교 | [비교 결과](docs/autotc/): 10개 중 7개 매핑 확실, 3개는 근거 점수와 함께 '불확실'로 남김. TC 내용이 맞는지는 사람이 채점 |

## 테스트 전략

1. **요구사항 ID 기반**: 모든 테스트는 [요구사항](docs/01_REQUIREMENTS.md)의 ID에 연결된다. ID 없는 테스트는 공통 동작(헬스체크 등)만.
2. **API 우선, UI는 핵심 흐름만**: 규칙·경계값·보안은 API에서 촘촘히, UI는 사용자가 실제로 겪는 흐름 위주로 얇게.
3. **결정적 데이터**: 세션 시작 시 `/api/qa/reset`으로 시드를 복원한다. 특수 목적 상품(품절·판매중지·재고 3개·`%` 포함 이름)을 시드에 고정해 경계 조건을 매번 같은 데이터로 검증한다.
4. **에러 형식까지 검증**: 상태코드뿐 아니라 `{code, message, detail}` 형식과 `code` 값을 함께 확인한다.
5. **동시성은 실제로 병렬 요청**: 스레드로 동시에 요청을 보내고, 결과 개수 + 재고 + 원장 정합성(`/api/qa/integrity`)을 함께 확인한다.
6. **상태 전이표는 테스트에 따로 적는다**: 구현의 표를 import하지 않아 같은 실수가 복사되지 않게 한다.
7. **장애는 서버가 실제로 실패하게 만든다**: 테스트 코드에서 응답을 가로채지(mock) 않고 서버 내부 토글로 실패시켜, 재시도·복구·정합성까지 한 번에 검증한다. 장애 테스트는 끝날 때 항상 전부 해제한다(fixture).
8. **회귀**: 단계가 추가돼도 이전 단계 테스트를 CI에서 전부 함께 실행한다. 발견한 버그는 재현 테스트를 먼저 추가한다.

## 한계 (현재 기준)

- 토스 Sandbox는 결제·취소까지 실제로 검증했지만, **토스가 실제로 보내는 웹훅은 받지 못했다.** ngrok으로 웹훅 경로만 열고 개발자센터에 등록해 결제·취소를 했지만 0건 — 결제는 토스 공용 테스트 상점(`tvivarepublica`)으로 처리되고 개인 개발자 계정은 MID가 없어 웹훅이 연결되지 않는다(상점 계약 필요). 웹훅은 같은 형식으로 보낸 요청으로만 검증했고, 웹훅 없이도 승인 시 재조회·대사 배치로 상태가 맞는 것을 실측했다.
- 주문 결제 기한(5분)이 카드사 앱 인증 시간보다 짧아 인증을 마쳐도 결제가 실패한 적이 있다(실결제 중 2회) → 토스 결제창을 열기 직전 기한을 지금+15분(주문 생성+20분 상한)으로 늘리도록 고쳤다(ORD-05). 20분을 넘기는 인증은 여전히 실패하며, 이때 토스는 승인 전이라 돈은 빠져나가지 않는다.
- 토스 결제창은 카드사 앱 인증이 필요해 E2E로 자동화하지 않았다(수동 1회 검증).
- 부분 취소는 금액 기준이라 재고를 복구하지 않는다(전체 취소 시에만 복구).
- PG 호출 중 주문 행 잠금을 쥐고 있다. 실제 PG가 느리면 같은 주문의 다른 요청이 대기한다(PG 지연 장애는 아직 없음 — 후보).
- 장애 설정은 프로세스 메모리에 캐시한다. API 서버를 여러 대 띄우면 다른 서버에 반영되지 않는다(단일 프로세스 전제).
- Mock PG 웹훅은 실패 시 재전송하지 않는다(실제 PG는 재시도). 누락은 대사로 복구한다.
- Docker Desktop(WSL2)에서 컨테이너 시계가 호스트보다 ~7% 빠르게 흐르고 수시로 보정된다. 지연 측정 테스트는 20% 허용 오차, JWT는 30초 leeway를 둔다.
- 만료 배치는 API 프로세스 안의 30초 주기 작업이다. 서버를 여러 대 띄우면 `SKIP LOCKED` 덕분에 중복 처리는 없지만 분리된 워커가 더 적절하다.
- 토큰은 localStorage에 저장한다 — XSS가 뚫리면 탈취될 수 있다. 출력 이스케이프와 CSP(`script-src 'self'`)로 막고 로그아웃 시 서버에서 폐기하지만, httpOnly 쿠키 전환(CSRF 대응 필요)은 하지 않았다.
- 로그인 잠금은 이메일 기준이다. 남의 계정을 일부러 잠그는 공격(계정 잠금 DoS)에 약하고, IP별 제한·CAPTCHA는 없다.
- 로그아웃은 '모든 기기 로그아웃'이다(`token_version`). 기기별 로그아웃은 안 된다.
- ZAP은 baseline(수동 스캔)만 돌린다. 능동 스캔(공격 요청)은 하지 않으며, API 공격 검증은 pytest가 맡는다.
- AutoTC는 기획서의 요구사항 ID를 지우고 문장을 바꿔 쓴다(18개 → 10개로 병합). 원래 ID는 문장 유사도로 추정하며, 기준은 실행 1회(10건)로 정한 값이라 재조정이 필요하다.
- QA 셋업 API로 만든 회원의 비밀번호는 로컬 전용 고정값(`QaUser1234`)이다. Toolkit이 쓰는 `.local` 이메일 회원은 로그인 API의 이메일 검사에 막혀 화면 로그인이 안 된다(일반 도메인은 됨).
- UI 테스트는 같은 DB를 공유하므로 병렬 실행하지 않는다(workers=1).
- 보안 테스트와 취약 모드는 자체 로컬 환경에서만 실행한다. 페이로드는 대표 유형 위주이며 퍼저 수준은 아니다.

## AI 사용 범위

코드와 테스트는 AI(Claude Code)가 작성했습니다. 사용자가 맡는 영역(검증 포인트 설계, 규칙 확정, 결과 판정)과 체크리스트는 [07_AI_USER_BOUNDARY.md](docs/07_AI_USER_BOUNDARY.md)에 있고, 변경 이유와 검증 포인트는 [docs/changes/](docs/changes/)에 기록합니다.
