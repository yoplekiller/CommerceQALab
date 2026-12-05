# 03. DB ERD

> 구현됨: 1단계 `users` `products` `cart_items` · 2단계 `coupons` `coupon_redemptions` `orders` `order_items` `order_status_history` `stock_movements` (Alembic `0001`) · 3단계 `payments` `payment_cancels` `idempotency_keys` `mock_pg_transactions` (`0002`). 5단계 `fault_configs` `webhook_events`(+`payment_key`, `note`, `received_count`) (`0003`). 6단계 `login_attempts`, `users.token_version` (`0004`). 나머지는 해당 단계에서 추가한다.
>
> `idempotency_keys(user_id, key UK, endpoint, request_hash, status_code, response_body)` — 승인 요청 재생용. `mock_pg_transactions` — Mock PG **쪽** 데이터(외부 시스템 흉내)라 우리 결제 테이블과 분리. `payments`에 `failure_code`(거절 사유) 추가, `idempotency_key` 컬럼은 별도 테이블로 대체.

```mermaid
erDiagram
  users ||--o{ cart_items : has
  products ||--o{ cart_items : in
  users ||--o{ orders : places
  orders ||--|{ order_items : contains
  products ||--o{ order_items : ordered
  orders ||--o{ payments : paid_by
  payments ||--o{ payment_cancels : cancelled_by
  payments ||--o{ webhook_events : notified_by
  products ||--o{ stock_movements : changes
  orders ||--o{ stock_movements : causes
  coupons ||--o{ orders : applied_to
  coupons ||--o{ coupon_redemptions : redeemed
  users ||--o{ coupon_redemptions : uses
  orders ||--o| coupon_redemptions : records
  orders ||--o{ order_status_history : logs

  users {
    int id PK
    string email UK
    string password_hash
    string role "customer|admin"
    datetime created_at
  }
  products {
    int id PK
    string name
    string category
    int price "KRW"
    int stock "CHECK >= 0"
    bool is_active
    datetime created_at
  }
  cart_items {
    int id PK
    int user_id FK
    int product_id FK
    int quantity "1..99"
    datetime created_at
  }
  coupons {
    int id PK
    string code UK
    string type "FIXED|PERCENT"
    string name
    int value
    int max_discount "PERCENT 상한"
    int min_order_amount
    datetime expires_at
    int usage_limit "NULL=무제한"
    int used_count "CHECK <= usage_limit"
    bool is_active
  }
  coupon_redemptions {
    int id PK
    int user_id FK "UK(user_id, coupon_id)"
    int coupon_id FK
    int order_id FK "UK"
    datetime created_at
  }
  orders {
    int id PK
    string order_no UK "PG orderId"
    int user_id FK
    int coupon_id FK
    string status
    int items_amount
    int discount_amount
    int total_amount "결제 요청 금액"
    datetime expires_at "결제 대기 만료"
    datetime created_at
  }
  order_items {
    int id PK
    int order_id FK
    int product_id FK
    string product_name "주문 시점 스냅샷"
    int unit_price "주문 시점 스냅샷"
    int quantity
  }
  order_status_history {
    int id PK
    int order_id FK
    string from_status
    string to_status
    string reason
    datetime created_at
  }
  payments {
    int id PK
    int order_id FK
    string provider "MOCK|TOSS"
    string payment_key UK "PG 발급 키"
    string idempotency_key UK
    string status
    int amount
    int cancelled_amount
    string method "카드/간편결제 등 종류만"
    datetime approved_at
  }
  payment_cancels {
    int id PK
    int payment_id FK
    int amount
    string reason
    string pg_transaction_key
    datetime created_at
  }
  webhook_events {
    int id PK
    int payment_id FK
    string event_id UK "중복 수신 방지"
    string event_type
    json payload
    string process_status "RECEIVED|APPLIED|IGNORED|FAILED"
    datetime received_at
  }
  stock_movements {
    int id PK
    int product_id FK
    int order_id FK
    int delta "+복구 / -차감"
    string reason "INITIAL|RESERVE|RELEASE|ADJUST"
    string memo
    datetime created_at
  }
  fault_configs {
    string key PK
    bool enabled
    json params
    datetime updated_at
  }
```

## 정합성 규칙 (`GET /api/qa/integrity`, 3단계에서 전부 구현)

| ID | 규칙 |
|---|---|
| INT-01 | `products.stock` = `stock_movements.delta` 합계 (시드 재고는 `INITIAL`로 기록) |
| INT-02 | `orders.status = PAID` 이상이면 `payments.status = DONE`인 결제가 정확히 1건 있다 |
| INT-03 | `payments.cancelled_amount` = `payment_cancels.amount` 합계 ≤ `payments.amount` |
| INT-04 | `orders.total_amount` = `items_amount - discount_amount` = `payments.amount` |
| INT-05 | `orders.items_amount` = Σ(`order_items.unit_price × quantity`) |
| INT-06 | `CANCELLED` 주문의 예약 재고는 모두 `RELEASE` 되어 있다 |

## 민감정보 원칙
- 카드번호·CVC·유효기간은 **어떤 테이블에도 저장하지 않는다**. `payments.method`에는 결제수단 종류만 저장한다.
- `webhook_events.payload` 저장 전에 결제수단 상세 필드를 마스킹한다(4단계).
