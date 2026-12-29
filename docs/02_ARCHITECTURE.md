# 02. 시스템 아키텍처

## 1. 전체 구성

```mermaid
flowchart LR
  subgraph Client
    B[브라우저<br/>React + TS]
    PW[Playwright<br/>UI 테스트]
    PT[Pytest + Requests<br/>API 테스트]
  end

  subgraph Docker Compose
    W[web<br/>nginx: 정적파일 + /api 프록시]
    A[api<br/>FastAPI]
    D[(db<br/>PostgreSQL 16)]
  end

  subgraph PG["결제 (3단계~)"]
    M[MockPG<br/>api 내부 모듈]
    T[토스페이먼츠<br/>Sandbox API]
  end

  B --> W --> A --> D
  PW --> W
  PT --> A
  A -. PG 어댑터 .-> M
  A -. PG 어댑터 .-> T
  T -. 웹훅 4단계 .-> A
```

- 브라우저는 nginx(`web`)만 호출하고, nginx가 `/api/*`를 FastAPI로 넘긴다. **출처(origin)가 같아서 CORS 설정이 필요 없다.**
- API 테스트는 FastAPI를 직접 호출한다(`API_BASE_URL`). UI 테스트는 nginx를 호출한다(`WEB_BASE_URL`).

## 2. 백엔드 계층

```
backend/app/
├── main.py            # 앱 생성, 라우터 등록, 시작 시 테이블 생성
├── config.py          # 환경변수(pydantic-settings)
├── db.py              # 엔진/세션
├── models.py          # SQLAlchemy 모델
├── schemas.py         # 요청/응답 스키마(Pydantic)
├── security.py        # 비밀번호 해시, JWT, 현재 사용자 의존성
├── errors.py          # 공통 에러 형식 {code, message}
├── seed.py            # 테스트 데이터
└── routers/
    ├── auth.py        # /api/auth
    ├── products.py    # /api/products
    ├── cart.py        # /api/cart
    └── qa.py          # /api/qa  (QA 전용, 운영 비활성)
```

이후 단계에서 추가할 모듈:

| 모듈 | 역할 | 단계 |
|---|---|---|
| `services/orders.py` | 주문 생성, 상태 전이 검증, 재고 예약·복구 | 2 ✅ |
| `payments/base.py` | `PaymentGateway` 인터페이스(confirm / cancel / get / find_by_order) | 3 ✅ |
| `payments/mock_pg.py` | 자체 Mock PG: 장애 주입 훅·웹훅 전송 포함 | 3·5 ✅ |
| `payments/toss_pg.py` | 토스페이먼츠 Sandbox 연동 | 4 |
| `faults.py` | 장애 카탈로그·저장소(DB + 메모리 캐시) + HTTP 미들웨어, 도메인 훅은 `faults.active()/enabled()` | 5 ✅ |
| `routers/webhooks.py` · `services/payments.sync_from_pg/reconcile` | 웹훅 수신·대사 (PG 재조회 기반 동기화) | 5 ✅ |
| `log_safety.py` · `logging_setup.py` | 민감정보 제거·HMAC 가명 / 한 줄 JSON 로그 | 8-1 |
| `request_context.py` | 요청 ID(`X-Request-ID`)와 접근 로그 | 8-1 |
| `security_events.py` | 보안 이벤트 구조(분류·규칙·시도·탐지·차단·결과 + 증거) | 8-1, 8-2 |
| `detection.py` | SQLi 의심 입력 규칙, 60초 로그인 실패 집계(메모리) | 8-2 |
| `services/orders.integrity_report` | 주문·결제·재고 정합성 검사 (INT-01~06 + 상태 매핑) | 3 ✅ |

## 3. 핵심 설계 결정

| 결정 | 이유 |
|---|---|
| PG를 어댑터로 분리(`MockPG` / `TossPG`) | 실제 PG는 장애를 마음대로 재현할 수 없다. 장애 시나리오는 MockPG, 실제 연동 검증은 TossPG로 역할을 나눈다. |
| 장애 주입을 **서버 내부 토글**로 구현 | 테스트 코드가 응답을 가로채는(mock) 방식이 아니라, 서버가 실제로 실패해야 UI·재시도·정합성까지 함께 검증할 수 있다. |
| QA API를 `APP_ENV` + 토큰 두 겹으로 보호 | 실수로 운영 환경에서 데이터 초기화·장애 주입이 실행되는 것을 막는다. |
| 금액은 정수(KRW) | float 반올림 오차 때문에 정합성 검증이 흔들리는 것을 막는다. |
| 1단계는 `create_all`, 2단계부터 Alembic | MVP는 초기화가 잦아 마이그레이션 이력이 의미 없다. 주문·결제 테이블이 생기는 2단계부터 스키마 이력을 관리한다. |

## 4. 외부 프로젝트 연동 지점 (향후)

| 프로젝트 | 연동 방식 |
|---|---|
| AutoTC | `docs/01_REQUIREMENTS.md`의 요구사항 ID를 AutoTC 입력으로 넣어 TC를 생성하고, 이 저장소의 테스트와 ID로 매핑한다. |
| CommerceQAToolkit | Toolkit의 `targets/*.yaml`에 이 Lab을 대상으로 등록해 주문 자동생성·상태 진행 도구를 재사용한다(QA API 계약을 맞춤). |
| DefectLens | Allure 결과와 실패 증적(스크린샷·trace·응답 본문)을 DefectLens 입력으로 넘겨 결함 분석에 사용한다. |

연동을 위해 지키는 원칙: **요구사항 ID를 테스트 이름·마커에 남기고, 에러 응답 형식(`{code, message}`)을 고정한다.**
