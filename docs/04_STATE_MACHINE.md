# 04. 주문 · 결제 상태 전이도

## 1. 주문 (orders.status)

```mermaid
stateDiagram-v2
  [*] --> PENDING_PAYMENT: 주문 생성(재고 예약)
  PENDING_PAYMENT --> PAID: 결제 승인 성공
  PENDING_PAYMENT --> CANCELLED: 사용자 취소 / 결제 만료(재고 복구)
  PENDING_PAYMENT --> PAYMENT_FAILED: 결제 승인 실패
  PAYMENT_FAILED --> PENDING_PAYMENT: 재시도(만료 전)
  PAYMENT_FAILED --> CANCELLED: 만료(재고 복구)
  PAID --> PREPARING: 관리자 출고 준비
  PAID --> PARTIALLY_CANCELLED: 부분 취소
  PAID --> CANCELLED: 전체 취소(환불 + 재고 복구)
  PARTIALLY_CANCELLED --> PARTIALLY_CANCELLED: 추가 부분 취소
  PARTIALLY_CANCELLED --> CANCELLED: 잔액 전부 취소
  PARTIALLY_CANCELLED --> PREPARING: 남은 상품 출고 준비
  PREPARING --> SHIPPED: 송장 등록
  SHIPPED --> DELIVERED: 배송 완료
  DELIVERED --> [*]
  CANCELLED --> [*]
```

### 허용 전이표 (이 표에 없는 전이 = 409 `INVALID_STATE_TRANSITION`)

| 현재 \ 다음 | PENDING_PAYMENT | PAYMENT_FAILED | PAID | PARTIALLY_CANCELLED | PREPARING | SHIPPED | DELIVERED | CANCELLED |
|---|---|---|---|---|---|---|---|---|
| PENDING_PAYMENT | | ✅ | ✅ | | | | | ✅ |
| PAYMENT_FAILED | ✅ | | | | | | | ✅ |
| PAID | | | | ✅ | ✅ | | | ✅ |
| PARTIALLY_CANCELLED | | | | ✅ | ✅ | | | ✅ |
| PREPARING | | | | | | ✅ | | |
| SHIPPED | | | | | | | ✅ | |
| DELIVERED | | | | | | | | |
| CANCELLED | | | | | | | | |

- 출고 준비(`PREPARING`) 이후에는 취소할 수 없다(반품은 범위 밖).
- 모든 전이는 `order_status_history`에 남긴다.
- 구현: `backend/app/services/orders.py`의 `ALLOWED`와 `transition()`이 유일한 입구. 테스트(`tests/api/test_order_state.py`)는 이 표를 **따로 옮겨 적어** 64칸 전부 검증한다.
- `CANCELLED`로 갈 때 부수효과: 남은 예약 재고 복구(여러 번 불려도 한 번만), 결제 전 상태에서 왔으면 쿠폰 복구.
- 누가 바꾸나: 사용자=결제 전 취소만 · 관리자=`PREPARING`/`SHIPPED`/`DELIVERED`만 · 만료 배치=결제 전 → `CANCELLED` · 결제 관련 상태=3단계 결제 흐름 (그 전까지는 QA API `/api/qa/orders/{no}/transition`이 대신함)

## 2. 결제 (payments.status)

토스페이먼츠 Payment 객체의 `status` 값과 이름을 맞춘다. **4단계(토스 연동) 착수 시 공식 문서에서 값 목록을 다시 확인한다.**

3단계 구현: 우리 `payments` 테이블에는 승인 시도 결과만 저장하므로 `DONE` · `ABORTED` · `PARTIAL_CANCELED` · `CANCELED` 네 가지만 쓴다. `READY`(결제창 인증 완료, 승인 전)는 Mock PG 쪽 `mock_pg_transactions`에만 있다.

```mermaid
stateDiagram-v2
  [*] --> READY: 결제 생성
  READY --> IN_PROGRESS: 인증 완료(승인 대기)
  IN_PROGRESS --> DONE: 승인 성공
  IN_PROGRESS --> ABORTED: 승인 실패
  READY --> EXPIRED: 유효시간 만료
  DONE --> PARTIAL_CANCELED: 부분 취소
  PARTIAL_CANCELED --> PARTIAL_CANCELED: 추가 부분 취소
  DONE --> CANCELED: 전체 취소
  PARTIAL_CANCELED --> CANCELED: 잔액 취소
```

## 3. 주문 ↔ 결제 매핑 (정합성 검사 기준)

| 결제 상태 | 기대 주문 상태 |
|---|---|
| (결제 없음), READY, IN_PROGRESS | PENDING_PAYMENT |
| ABORTED | PAYMENT_FAILED 또는 CANCELLED |
| EXPIRED | CANCELLED |
| DONE | PAID / PREPARING / SHIPPED / DELIVERED |
| PARTIAL_CANCELED | PARTIALLY_CANCELLED / PREPARING / SHIPPED / DELIVERED |
| CANCELED | CANCELLED |

이 매핑에서 벗어나면 정합성 검사에서 `STATE_MISMATCH`로 보고한다. 5단계 장애 모드 "주문·결제 상태 불일치"는 이 매핑을 일부러 깨는 시나리오다.

## 4. 결제 승인 시퀀스 (3단계 목표)

```mermaid
sequenceDiagram
  participant C as 브라우저
  participant A as API
  participant P as PG(Mock/Toss)
  participant D as DB
  C->>A: POST /api/orders (장바구니)
  A->>D: 주문 생성 PENDING_PAYMENT + 재고 예약
  A-->>C: orderNo, totalAmount
  C->>P: 결제창 인증(카드 정보는 PG에만)
  P-->>C: successUrl?paymentKey&orderId&amount
  C->>A: POST /api/payments/confirm (Idempotency-Key)
  A->>D: 주문 행 잠금, 금액 비교(변조면 거부)
  A->>P: 승인 요청
  P-->>A: DONE
  A->>D: payments DONE, orders PAID (하나의 트랜잭션)
  A-->>C: 결제 완료
  P--)A: 웹훅(상태 변경) → 이미 반영됐으면 IGNORED
```

**장애 지점**: ① PG 승인 실패 ② PG 성공 후 DB 반영 실패(= "결제 성공 후 주문 생성 실패") ③ 같은 Idempotency-Key 중복 요청 ④ 웹훅 중복·누락·지연. ②번은 PG 망취소(승인 취소) 또는 웹훅·대사(reconciliation)로 복구하는 흐름을 검증한다.
