# 2026-12-05 · 0단계 설계 + 1단계 MVP

## 무엇을 했나
- 설계 문서 7개 (`docs/01~07`)
- Docker Compose: `db`(PostgreSQL 16, 호스트 5433) · `api`(FastAPI) · `web`(nginx + React 빌드)
- API: 회원가입·로그인(JWT)·내 정보, 상품 목록(검색·필터·정렬·페이징)·카테고리·상세, 장바구니 CRUD, 관리자 회원 목록, QA 초기화·상태
- 화면: 로그인/회원가입, 상품 목록, 장바구니
- 테스트: API 72개, Playwright 4개, GitHub Actions CI(+Allure 결과·Playwright 리포트 아티팩트)

## 개발 중 발견하고 고친 문제 3건

| # | 증상 | 원인 | 수정 | 재발 방지 |
|---|---|---|---|---|
| 1 | API 컨테이너가 `Waiting for application startup`에서 멈추고 unhealthy | 시작 시 시드 여부를 확인한 세션이 **열린 채로** `drop_all` 호출 → 자기 트랜잭션이 쥔 `users` 잠금을 DROP이 기다리는 자기 교착 | 세션을 닫은 뒤 초기화 | `seed.py` 주석 |
| 2 | 시드 계정 로그인이 422 | `@qa.local`의 `.local`은 예약 도메인이라 `email-validator`가 거부 | 문서·테스트용 예약 도메인 `example.com`(RFC 2606)으로 변경 | 로그인 테스트가 바로 잡아냄 |
| 3 | E2E 반복 실행 시 `beforeAll`의 reset이 간헐 500 | Playwright 워커들이 동시에 `/api/qa/reset` → `DROP TABLE`끼리 충돌 | `pg_advisory_xact_lock`으로 직렬화 + DROP/CREATE/INSERT를 한 트랜잭션으로 묶음, E2E `workers: 1` | `test_concurrent_resets_are_serialized` (5개 동시 호출 → 전부 200) |

추가로 E2E 품절 테스트가 실패했는데, 이건 **테스트 쪽 문제**였다: 검색 응답 전 초기 목록(12개)에서 `add-to-cart`를 찾아 strict mode 위반. 결과 개수(`총 1개`) 반영을 먼저 기다리고 카드 범위로 좁혀 해결. `--repeat-each=3`으로 12/12 통과 확인.

## 핵심 코드

**정렬 화이트리스트 (SEC-01)** — 사용자 입력을 SQL에 넣지 않고 미리 정한 조합에서만 고른다. 타입이 `Literal`이라 그 외 값은 FastAPI가 422로 막는다.
```python
SORTS = {"newest": (Product.created_at.desc(), Product.id.desc()), ...}
SortKey = Literal["newest", "price_asc", "price_desc", "name"]
```

**LIKE 이스케이프** — `100%` 검색이 전체 매칭되지 않게 `% _ \`를 이스케이프.

**IDOR (CART-01)** — 남의 항목은 "없음"과 같은 404로 응답해 존재 여부를 숨긴다.
```python
if item is None or item.user_id != user.id:
    raise AppError(404, "NOT_FOUND", "장바구니 항목을 찾을 수 없습니다")
```

**로그인 실패 (AUTH-03)** — 계정이 없어도 더미 해시로 bcrypt 비교를 수행해 응답 메시지·시간 차이로 계정 존재가 드러나지 않게 한다.

**JWT 검증** — `algorithms=["HS256"]` 고정으로 `alg: none` 토큰을 거부.

## 검증 포인트 (어떤 assertion이 무엇을 확인하나)

| 테스트 | 확인 내용 |
|---|---|
| `test_password_rule_boundaries` | 7/8/64/65자 경계 + 숫자만/영문만 |
| `test_login_failure_does_not_reveal_account_existence` | 틀린 비밀번호와 없는 계정의 응답 메시지가 **완전히 같음** |
| `test_tampered_and_alg_none_tokens_rejected` | payload 변조(관리자 사칭), `alg:none`, 형식 오류 모두 401 |
| `test_search_percent_is_literal` | `100%` → 1건, `_` → 0건 (와일드카드로 해석되면 다수) |
| `test_sort_rejects_unknown_value` | `id; DROP TABLE products` 등 → 422 |
| `test_stock_boundary` | 재고 3에 3개 성공, 1개 더 → 409 + `detail`에 요청/재고 수량 |
| `test_client_price_is_ignored` | 요청에 `price: 1`을 넣어도 합계는 서버 가격 |
| `test_idor_other_users_cart_item_is_not_found` | user2가 user1 항목 수정·삭제 → 404, **없는 ID와 응답 동일**, user1 데이터 불변 |
| `test_sqli_in_search_is_treated_as_text` | `' OR '1'='1` → 0건(참이 되면 29건), 이후 테이블 정상 |
| `test_concurrent_resets_are_serialized` | 동시 reset 5개 전부 200, 결과 시드 수 정확 |

## 사용자 검증 포인트
[07_AI_USER_BOUNDARY.md](../07_AI_USER_BOUNDARY.md) 1단계 체크리스트 참고. 특히:
- 동시 reset 회귀 테스트가 **수정 전 코드에서 실제로 실패하는지** 직접 확인해 보기 (`seed.py`의 advisory lock 줄을 지우고 재빌드 → 실행)

## 면접 예상 질문
- **Q. 남의 리소스 접근에 403이 아니라 404를 준 이유는?**
  A. 403은 "그 ID가 존재한다"는 정보를 준다. 순차 ID라 열거 공격으로 다른 사용자의 데이터 존재 여부를 알아낼 수 있어서, 없는 ID와 구분되지 않게 404로 통일했고 테스트에서 두 응답이 완전히 같은지까지 확인한다.
- **Q. 재고 검사를 장바구니에서 하면 충분한가?**
  A. 아니다. 담은 뒤 재고가 바뀔 수 있어서 장바구니 검사는 사용자 안내용이고, 실제 보장은 2단계 주문 생성 시 행 잠금 + 조건부 UPDATE로 한다. 동시 주문 N건에서 초과판매 0을 테스트로 검증할 예정이다.
- **Q. 테스트가 간헐적으로 실패했을 때 어떻게 접근했나?**
  A. 재시도로 덮지 않고 `--repeat-each`로 재현한 뒤 원인을 서버(동시 reset 충돌)와 테스트(응답 전 요소 탐색)로 나눴다. 서버 문제는 advisory lock + 트랜잭션으로 고치고 회귀 테스트를 추가했고, 테스트 문제는 대기 조건을 명시해 고쳤다.
- **Q. QA 초기화 API가 운영에서 실행되면?**
  A. `APP_ENV=production`이면 라우터 자체를 등록하지 않아 404이고, 그 외 환경에서도 `X-QA-Token`을 상수 시간 비교(`hmac.compare_digest`)로 검사한다.
