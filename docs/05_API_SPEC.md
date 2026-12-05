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

## 이후 단계 (예정)

| 단계 | Method | Path | 설명 |
|---|---|---|---|
| 2 | POST | `/api/coupons/validate` | 쿠폰 검증·할인액 계산 |
| 2 | POST | `/api/orders` | 장바구니 → 주문(PENDING_PAYMENT, 재고 예약) |
| 2 | GET | `/api/orders`, `/api/orders/{order_no}` | 내 주문 |
| 2 | POST | `/api/orders/{order_no}/cancel` | 결제 전 취소 |
| 2 | PATCH | `/api/admin/orders/{order_no}/status` | 배송 상태 변경(admin) |
| 2 | PATCH | `/api/admin/products/{id}/stock` | 재고 조정(admin) |
| 3 | POST | `/api/payments/confirm` | 승인 (`Idempotency-Key` 헤더) |
| 3 | POST | `/api/payments/{payment_key}/cancel` | 전체/부분 취소 `{cancel_amount?, reason}` |
| 4 | POST | `/api/webhooks/toss` | 토스 웹훅 수신 |
| 4 | GET | `/api/qa/integrity` | 정합성 검사 결과 |
| 5 | GET/PUT | `/api/qa/faults`, `/api/qa/faults/{key}` | 장애 모드 조회·설정 |
| 5 | POST | `/api/qa/faults/reset` | 장애 모드 전체 해제 |
