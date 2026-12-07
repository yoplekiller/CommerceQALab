# 05. API 명세

- 기본 경로: `/api` · Swagger: `/api/docs` · OpenAPI JSON: `/api/openapi.json`
- 인증: `Authorization: Bearer <JWT>`
- 금액 단위: 원(KRW, 정수)
- 에러 형식(모든 4xx/5xx 공통):

```json
{ "code": "OUT_OF_STOCK", "message": "재고가 부족합니다", "detail": null }
```

| HTTP | code 예시 | 의미 |
|---|---|---|
| 400 | `BAD_REQUEST` | 비즈니스 규칙 위반 |
| 401 | `UNAUTHORIZED` | 토큰 없음·만료·위조, 로그인 실패 |
| 403 | `FORBIDDEN` | 권한 부족(관리자 전용), QA 토큰 불일치 |
| 404 | `NOT_FOUND` | 없음 또는 남의 리소스(IDOR 방지) |
| 400 | `QUANTITY_LIMIT` | 장바구니 한 상품 합산 수량 99 초과 |
| 409 | `CONFLICT` · `EMAIL_TAKEN` · `OUT_OF_STOCK` · `INVALID_STATE_TRANSITION` | 상태 충돌 |
| 422 | `VALIDATION_ERROR` | 입력 형식 오류 (`detail`에 필드 목록) |
| 500 | `INTERNAL_ERROR` | 서버 오류(스택트레이스 비노출) |

---

## 1단계 (구현됨)

### 헬스체크
| Method | Path | 인증 | 응답 |
|---|---|---|---|
| GET | `/api/health` | - | `200 {"status":"ok","db":"ok","env":"local"}` |

### 인증
| Method | Path | 인증 | 요청 | 응답 |
|---|---|---|---|---|
| POST | `/api/auth/register` | - | `{email, password}` | `201 {id, email, role, created_at}` · 409 `EMAIL_TAKEN` · 422 |
| POST | `/api/auth/login` | - | `{email, password}` | `200 {access_token, token_type:"bearer", expires_in}` · 401 |
| GET | `/api/auth/me` | 필요 | - | `200 {id, email, role, created_at}` · 401 |

### 상품
| Method | Path | 인증 | 설명 |
|---|---|---|---|
| GET | `/api/products` | - | 목록. 쿼리: `q`, `category`, `min_price`, `max_price`, `in_stock`(bool), `sort`(`newest`\|`price_asc`\|`price_desc`\|`name`), `page`, `size` |
| GET | `/api/products/categories` | - | 활성 상품의 카테고리 목록 `["가전", ...]` |
| GET | `/api/products/{id}` | - | 상세 · 비활성/없음 404 |

목록 응답:
```json
{ "items": [{"id":1,"name":"무선 이어폰","category":"가전","price":89000,"stock":12}],
  "page": 1, "size": 20, "total": 30 }
```

### 장바구니
| Method | Path | 인증 | 요청 | 응답 |
|---|---|---|---|---|
| GET | `/api/cart` | 필요 | - | `200 Cart` |
| POST | `/api/cart/items` | 필요 | `{product_id, quantity}` | `201 Cart` · 404(상품) · 400 `QUANTITY_LIMIT`(합산 99 초과) · 409 `OUT_OF_STOCK`(detail: product_id·stock·requested) · 422(수량 범위) |
| PATCH | `/api/cart/items/{item_id}` | 필요 | `{quantity}` | `200 Cart` · 404(없음/남의 항목) · 409 |
| DELETE | `/api/cart/items/{item_id}` | 필요 | - | `200 Cart` · 404 |
| DELETE | `/api/cart` | 필요 | - | `200 Cart`(비움) |

Cart 응답 — 금액은 서버가 현재 가격으로 계산:
```json
{ "items": [{"id":3,"product_id":1,"name":"무선 이어폰","unit_price":89000,"quantity":2,"subtotal":178000}],
  "total_quantity": 2, "total_amount": 178000 }
```

### 관리자
| Method | Path | 인증 | 설명 |
|---|---|---|---|
| GET | `/api/admin/users` | admin | 회원 목록(비밀번호 해시 비노출) · customer는 403 |

### QA 전용 (`APP_ENV=production`이면 전부 404)
| Method | Path | 헤더 | 설명 |
|---|---|---|---|
| POST | `/api/qa/reset` | `X-QA-Token` | 전체 삭제 후 기본 시드 입력. `200 {users, products}` · 토큰 없음/불일치 403. 동시 호출 시 advisory lock으로 직렬화, 한 트랜잭션으로 실행 |
| GET | `/api/qa/status` | `X-QA-Token` | 테이블별 행 수 |

기본 시드 계정 (로컬 전용 비밀번호, `example.com`은 RFC 2606 예약 도메인):

| 역할 | 이메일 | 비밀번호 |
|---|---|---|
| admin | `admin@example.com` | `Admin1234` |
| customer | `user1@example.com` | `User1234` |
| customer | `user2@example.com` | `User1234` |

---

## 2단계 (구현됨)

### 쿠폰 · 주문
| Method | Path | 인증 | 요청 | 응답 |
|---|---|---|---|---|
| POST | `/api/coupons/validate` | 필요 | `{code}` | `200 {code, name, items_amount, discount_amount, total_amount}` (현재 장바구니 기준, 사용 처리 안 함) · 404 `COUPON_NOT_FOUND` · 400 `COUPON_EXPIRED` / `COUPON_MIN_ORDER_NOT_MET` · 409 `COUPON_ALREADY_USED` / `COUPON_EXHAUSTED` |
| POST | `/api/orders` | 필요 | `{coupon_code?}` (문자열 1개, 배열이면 422) | `201 Order` · 400 `CART_EMPTY` · 409 `OUT_OF_STOCK`(detail: 부족 상품 목록) / `PRODUCT_UNAVAILABLE` / 쿠폰 오류 |
| GET | `/api/orders` | 필요 | - | `200 Order[]` 최신순 |
| GET | `/api/orders/{order_no}` | 필요 | - | `200 Order + history[]` · 404(없음/남의 주문) |
| POST | `/api/orders/{order_no}/cancel` | 필요 | - | `200` · 409 `INVALID_STATE_TRANSITION`(결제 후) · 404 |
| POST | `/api/orders/{order_no}/payment-window` | 필요 | - | 토스 결제창 열기 직전 결제 기한 연장(지금+15분, 생성+20분 상한, ORD-05). `200`(OrderOut) · 409 `ORDER_EXPIRED` · 409 `ORDER_NOT_PAYABLE` · 404(남의 주문) |

Order 응답:
```json
{ "order_no": "ORD-20261205-3AE794707E", "status": "PENDING_PAYMENT",
  "items_amount": 89000, "discount_amount": 8900, "total_amount": 80100, "coupon_code": "PCT10",
  "expires_at": "2026-12-05T03:32:52Z", "created_at": "2026-12-05T03:27:52Z",
  "items": [{"product_id": 1, "product_name": "무선 이어폰", "unit_price": 89000, "quantity": 1}],
  "history": [{"from_status": null, "to_status": "PENDING_PAYMENT", "reason": "ORDER_CREATED", "created_at": "..."}] }
```

시드 쿠폰: `WELCOME5000`(5,000원, 5만원 이상) · `PCT10`(10%, 최대 2만원) · `EXPIRED1000`(만료) · `LIMITED1`(선착순 1명, 3,000원)

### 관리자 (2단계 추가)
| Method | Path | 설명 |
|---|---|---|
| GET | `/api/admin/orders?status=` | 전체 주문 |
| PATCH | `/api/admin/orders/{order_no}/status` | `{status, reason}` — `PREPARING`/`SHIPPED`/`DELIVERED`만. 그 외 400 `STATUS_NOT_ALLOWED_FOR_ADMIN`, 순서 위반 409 |
| PATCH | `/api/admin/products/{id}/stock` | `{delta(≠0), memo}` — 원장 ADJUST 기록. 음수 재고가 되면 409 `NEGATIVE_STOCK` |

### QA 전용 (2단계 추가)
| Method | Path | 설명 |
|---|---|---|
| GET | `/api/qa/integrity` | 정합성 검사 `{ok, issues[]}` (INT-01·05·06) |
| POST | `/api/qa/orders/{order_no}/transition` | `{status}` 상태 머신을 그대로 거치는 전이 (3단계 전까지 결제 결과 대용) |
| POST | `/api/qa/orders/{order_no}/force-status` | `{status}` 규칙·부수효과 없이 상태만 변경 (테스트 준비용, 이력에 `QA_FORCED`) |
| POST | `/api/qa/orders/{order_no}/expire-now` | 결제 기한을 과거로 |
| POST | `/api/qa/jobs/expire-orders` | 만료 배치 즉시 실행 → `{expired: [order_no]}` |
| GET | `/api/qa/stock-movements/{product_id}` | 재고 원장 |

---

## 3단계 (구현됨)

### 결제 흐름
```
1) POST /api/orders                → order_no, total_amount
2) POST /api/mock-pg/checkout      → payment_key        (실제 PG라면 브라우저의 결제창)
3) POST /api/payments/confirm      → 결제 승인 (Idempotency-Key 필수)
```

| Method | Path | 인증 | 요청 | 응답 |
|---|---|---|---|---|
| POST | `/api/mock-pg/checkout` | - | `{order_no, amount, scenario}` scenario=`SUCCESS`·`REJECT_CARD_PAYMENT`·`INSUFFICIENT_BALANCE` | `200 {payment_key, order_no, amount}` (`PG_PROVIDER=mock`일 때만 존재) |
| POST | `/api/payments/confirm` | 필요 + `Idempotency-Key` | `{payment_key, order_no, amount}` | `200 Payment` · 400 `IDEMPOTENCY_KEY_REQUIRED` / `AMOUNT_MISMATCH` / `PAYMENT_DECLINED`(detail.pg_code) / `PG_ERROR` · 409 `ALREADY_PAID` / `ORDER_EXPIRED` / `ORDER_NOT_PAYABLE` / `IDEMPOTENCY_IN_PROGRESS` · 422 `IDEMPOTENCY_KEY_REUSED` · 404(남의 주문) · 500 `PAYMENT_ROLLED_BACK`(DB 반영 실패 → 망취소) |
| POST | `/api/payments/{payment_key}/cancel` | 주문 주인 또는 admin | `{reason, cancel_amount?}` (생략 = 남은 금액 전체) | `200 Payment` · 400 `CANCEL_AMOUNT_EXCEEDS_BALANCE`(detail: balance·requested) · 409 `NOT_CANCELLABLE` · 404 |

Payment 응답:
```json
{ "payment_key": "mock_...", "provider": "MOCK", "status": "PARTIAL_CANCELED",
  "amount": 89000, "cancelled_amount": 30000, "balance": 59000,
  "method": "CARD", "failure_code": null, "approved_at": "2026-12-05T03:55:42Z" }
```

- 같은 `Idempotency-Key` 재요청 시 응답 헤더 `Idempotent-Replayed: true`
- `GET /api/orders/{order_no}` 응답에 `payments[]` 추가
- `GET /api/qa/integrity`: INT-01~06 + `STATE_MISMATCH`

---

## 5단계 (구현됨) — 장애 주입 · 웹훅 · 대사

### 장애 관리 (`/api/admin/*` = admin JWT, `/api/qa/*` = QA 토큰 — 같은 동작)
| Method | Path | 설명 |
|---|---|---|
| GET | `/faults` | 장애 카탈로그 11종 + 현재 설정 |
| PUT | `/faults/{key}` | `{enabled, params}` — 파라미터 검증 실패 422 `INVALID_FAULT_PARAMS`, 운영 403 |
| POST | `/faults/reset` | 전부 해제 (`/api/qa/reset`도 해제함) |
| GET | `/integrity` | 정합성 검사 |
| POST | `/jobs/reconcile` | 대사: PG 기록 기준으로 주문·결제 동기화 → `{fixed: [{order_no, payment_key, result, note}]}` |

| 장애 키 | 파라미터(기본값) | 효과 |
|---|---|---|
| `http.error` | status(500), path_prefix(/api/products), method(*), probability(1.0) | HTTP 400/401/403/404/500 |
| `http.latency` | delay_ms(2000), path_prefix, method, probability | 응답 지연 |
| `http.timeout` | timeout_ms(15000), path_prefix, method, probability | 기다렸다가 504 |
| `payment.decline` | code(REJECT_CARD_PAYMENT) | PG 승인 거절 |
| `payment.fail_after_approval` | compensate(true) | PG 승인 후 DB 실패 → 망취소(true) 또는 방치(false) |
| `payment.skip_order_update` | - | 결제만 저장, 주문 상태 유지 → 불일치 |
| `payment.duplicate_guard_off` | - | [취약] 결제된 주문 재승인 허용 |
| `webhook.duplicate` / `drop` / `delay` | times(3) / - / delay_ms(3000) | 웹훅 중복·누락·지연 |
| `stock.unsafe_reservation` | delay_ms(300) | [취약] 잠금 없는 재고 차감 |

HTTP 장애 응답: `{"code": "...", "message": "[장애 주입] ...", "detail": {"fault": "http.error"}}` + 헤더 `X-Fault-Injected`. `/api/qa`, `/api/admin/faults`, `/api/health`, `/api/webhooks`는 대상 제외.

### 웹훅
| Method | Path | 설명 |
|---|---|---|
| POST | `/api/webhooks/mock-pg` | 헤더 `X-Mock-Signature`(HMAC-SHA256) 필수, 틀리면 401 `INVALID_SIGNATURE`. `{event_id, event_type, data}` → `{result: APPLIED|IGNORED|FAILED|DUPLICATE, note}` |

### QA (5단계 추가)
| Method | Path | 설명 |
|---|---|---|
| GET | `/api/qa/webhook-events?payment_key=` | 수신 웹훅 (처리 결과·수신 횟수) |
| GET | `/api/qa/mock-pg/{payment_key}` | PG 쪽 기록 |

---

## 6단계 (구현됨) — 보안

| Method | Path | 설명 |
|---|---|---|
| POST | `/api/auth/login` | (변경) 연속 5회 실패 → 429 `ACCOUNT_LOCKED` `{detail: {retry_after_seconds}}`, 잠금 중엔 맞는 비밀번호도 거부 |
| POST | `/api/auth/logout` | 204. 이 사용자의 기존 토큰 전부 무효 (토큰의 `ver` ≠ DB `token_version` → 401) |
| GET | `/api/orders/{order_no}` | (변경) 결제 응답에 `cancels: [{amount, reason, created_at}]` 추가 |
| POST | `/api/qa/login-attempts/expire?email=` | 로그인 잠금 시간을 과거로 당김 (QA) |

취약 모드 3종 추가(장애 관리 API로 토글): `vuln.sqli_search`, `vuln.idor_orders`, `vuln.no_login_lockout`.

---

## 7단계 (구현됨) — 외부 QA 도구용 셋업 API (QA-08)

`X-QA-Token` 고정 헤더로 인증 (CommerceQAToolkit 같은 외부 도구는 회원별 JWT를 다룰 수 없다). `APP_ENV=production`이면 404.
**지름길 없음**: 주문은 장바구니 → `create_order` → Mock PG 승인 → `confirm_payment` 실제 경로를 거치므로 재고 예약·원장·쿠폰·장애 주입이 그대로 적용되고, 만든 데이터는 정합성 검사(INT-01~06)를 통과한다.

| Method | Path | 설명 |
|---|---|---|
| POST | `/api/qa/users` | 201 `{id, email, role}`. 이메일 형식만 검사(`qa+x@test.local` 허용 — 공개 가입은 `.local` 거부). 비밀번호는 로컬 전용 고정값 `QaUser1234`. 단 `.local` 이메일은 로그인 API(EmailStr)에서 거부돼 화면 로그인 불가. 중복 409 `EMAIL_TAKEN` |
| POST | `/api/qa/coupons` | 201. 1회용 쿠폰 발급 `{discount_type: FIXED\|PERCENT, value, max_discount?, min_order_amount=0, expires_in_days=30}` → 주문 시 CPN-01~05 규칙 적용 |
| POST | `/api/qa/orders` | 201 `OrderDetailOut`. `{user_id, items:[{product_id, quantity}], coupon_code?, pay=true, pay_scenario=SUCCESS\|REJECT_CARD_PAYMENT\|INSUFFICIENT_BALANCE}` — 그 회원 장바구니를 items로 덮어쓴 뒤 실제 주문·결제. `pay=false`면 PENDING_PAYMENT에서 멈춤. 같은 상품 두 줄은 합산 |
| GET | `/api/qa/orders/{order_no}` | 주문 상세 (소유자 무관) |
| POST | `/api/qa/orders/{order_no}/refund` | 전체 취소 = 실제 환불 흐름(PG 취소 → 결제 CANCELED → 주문 CANCELLED → 재고 복구). 환불할 결제 없으면 409 `NOT_CANCELLABLE`. `qa/transition`으로 PAID→CANCELLED 하면 결제가 DONE으로 남아 STATE_MISMATCH가 되기 때문에 따로 둠 |
| PUT | `/api/qa/products/{product_id}/stock` | `{stock}` 절대값 설정 → `{id, stock, delta}`. 차이는 원장에 ADJUST로 기록(INT-01 유지) |

연동 산출물: `integrations/commerce-qa-toolkit/`(Toolkit target 설정), `exports/defectlens/`(E2E가 만드는 DefectLens 입력), `integrations/autotc/traceability.py`(matrix·spec·compare).

---

## 이후 단계 (예정)

| 단계 | Method | Path | 설명 |
|---|---|---|---|
| 4 ✅ | POST | `/api/webhooks/toss` | 토스 웹훅 수신 → 5단계 `sync_from_pg` 재사용. **서명 필수**(없음·위조·변조 401 `INVALID_SIGNATURE`, 전송 시각 ±5분 밖 401 `STALE_WEBHOOK`, 보안 키 미설정 503) |
| 4 ✅ | GET | `/api/payments/config` | 로그인 필요. 화면 결제 방식 + 토스 **클라이언트 키**(공개 키)만. 시크릿 키는 내려주지 않음 |
