# Commerce QA Lab

결제·주문·재고·API·데이터 정합성·장애 대응·보안 테스트를 **직접 재현하고 검증**하기 위한 개인용 커머스 QA 플랫폼입니다.
쇼핑몰 기능은 테스트 대상으로만 존재하고, 핵심은 **장애 주입과 검증 자동화**입니다.

> 현재 단계: **3단계 완료** (회원·상품·장바구니 → 쿠폰·주문·재고 → Mock PG 결제·전체/부분 취소·멱등성·정합성 검사) — 토스 Sandbox·웹훅·장애 주입은 [로드맵](docs/06_ROADMAP.md) 순서대로 추가합니다.

## 아키텍처

```mermaid
flowchart LR
  B[브라우저 React+TS] --> W[nginx web :3000] -->|/api| A[FastAPI api :8000] --> D[(PostgreSQL :5433)]
  PT[pytest API 테스트] --> A
  PW[Playwright UI 테스트] --> W
  A --> M[MockPG]
  A -.4단계.-> T[토스페이먼츠 Sandbox]
```

| 구분 | 기술 |
|---|---|
| Frontend | React 19 + TypeScript + Vite (nginx로 서빙, `/api` 프록시) |
| Backend | FastAPI, SQLAlchemy 2, Alembic, Pydantic 2, JWT(PyJWT), bcrypt |
| DB | PostgreSQL 16 |
| 인프라 | Docker Compose |
| 테스트 | Pytest + Requests (API), Playwright (UI), Allure 리포트 |
| CI | GitHub Actions |

자세한 설계: [요구사항](docs/01_REQUIREMENTS.md) · [아키텍처](docs/02_ARCHITECTURE.md) · [ERD](docs/03_ERD.md) · [상태 전이도](docs/04_STATE_MACHINE.md) · [API 명세](docs/05_API_SPEC.md) · [로드맵](docs/06_ROADMAP.md) · [AI/사용자 역할 구분](docs/07_AI_USER_BOUNDARY.md)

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
| API | 210 | 1단계 72(인증·상품·장바구니·QA·보안 기본) · 2단계 108(전이표 64칸, 쿠폰, 주문, **재고 동시성**) · 3단계 30(**금액 변조 3종**, 카드 거절→재결제, 멱등성 재생·키 재사용·동시 요청, 다른 키 동시 승인, 결제 vs 만료 경합, 전체·부분 취소 경계, 동시 부분 취소, 정합성 검사가 불일치를 실제로 잡는지) |
| UI | 9 | 로그인 실패, 검색·필터·정렬, 담기→합계, 품절, 쿠폰 주문, 쿠폰 오류, 주문 취소, 결제→환불, 카드 거절→재결제 |

테스트 이름과 `@pytest.mark.req("CART-03")` 마커로 요구사항 ID를 추적하고, Allure에 `requirement` 라벨로 남깁니다.

## 테스트 전략

1. **요구사항 ID 기반**: 모든 테스트는 [요구사항](docs/01_REQUIREMENTS.md)의 ID에 연결된다. ID 없는 테스트는 공통 동작(헬스체크 등)만.
2. **API 우선, UI는 핵심 흐름만**: 규칙·경계값·보안은 API에서 촘촘히, UI는 사용자가 실제로 겪는 흐름 위주로 얇게.
3. **결정적 데이터**: 세션 시작 시 `/api/qa/reset`으로 시드를 복원한다. 특수 목적 상품(품절·판매중지·재고 3개·`%` 포함 이름)을 시드에 고정해 경계 조건을 매번 같은 데이터로 검증한다.
4. **에러 형식까지 검증**: 상태코드뿐 아니라 `{code, message, detail}` 형식과 `code` 값을 함께 확인한다.
5. **동시성은 실제로 병렬 요청**: 스레드로 동시에 요청을 보내고, 결과 개수 + 재고 + 원장 정합성(`/api/qa/integrity`)을 함께 확인한다.
6. **상태 전이표는 테스트에 따로 적는다**: 구현의 표를 import하지 않아 같은 실수가 복사되지 않게 한다.
7. **회귀**: 단계가 추가돼도 이전 단계 테스트를 CI에서 전부 함께 실행한다. 발견한 버그는 재현 테스트를 먼저 추가한다.

## 한계 (현재 기준)

- 실제 PG(토스 Sandbox)·웹훅·장애 주입은 아직 없다(4~5단계). 결제는 자체 Mock PG로만 동작한다.
- 부분 취소는 금액 기준이라 재고를 복구하지 않는다(전체 취소 시에만 복구).
- 망취소(PG 승인 후 DB 실패 시 자동 취소)는 구현했지만, 실패를 일으킬 장치가 5단계라 아직 자동 테스트가 없다.
- PG 호출 중 주문 행 잠금을 쥐고 있다. Mock PG는 즉시 응답하지만 실제 PG가 느리면 같은 주문의 다른 요청이 대기한다(5단계 지연 주입으로 측정 예정).
- 만료 배치는 API 프로세스 안의 30초 주기 작업이다. 서버를 여러 대 띄우면 `SKIP LOCKED` 덕분에 중복 처리는 없지만 분리된 워커가 더 적절하다.
- 토큰은 localStorage에 저장한다 — XSS 시 탈취 가능. 6단계에서 httpOnly 쿠키 전환을 검토한다.
- 로그인 시도 제한·로그아웃 시 토큰 무효화가 없다(6단계).
- UI 테스트는 같은 DB를 공유하므로 병렬 실행하지 않는다(workers=1).
- 보안 테스트는 기본 페이로드 수준이며, 자체 로컬 환경에서만 실행한다.

## AI 사용 범위

코드와 테스트는 AI(Claude Code)가 작성했습니다. 사용자가 맡는 영역(검증 포인트 설계, 규칙 확정, 결과 판정)과 체크리스트는 [07_AI_USER_BOUNDARY.md](docs/07_AI_USER_BOUNDARY.md)에 있고, 변경 이유와 검증 포인트는 [docs/changes/](docs/changes/)에 기록합니다.
