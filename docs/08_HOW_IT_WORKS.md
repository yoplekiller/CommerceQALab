# 08. 동작 설명 — 버튼을 누르면 안에서 무슨 일이 일어나나

구조(어떤 모듈이 있나)는 [02_ARCHITECTURE](02_ARCHITECTURE.md), 상태 규칙은 [04_STATE_MACHINE](04_STATE_MACHINE.md)에 있다.
이 문서는 **사용자 행동 하나마다 서버 안에서 일어나는 일을 순서대로** 적는다. 코드 위치는 `backend/app/` 기준.
(2026-12-08 코드 기준으로 작성. 숫자는 `config.py` 기본값)

---

## 1. 로그인 — `routers/auth.py`

1. 이메일로 `login_attempts` 행을 **잠근다**(`SELECT ... FOR UPDATE`). 잠그지 않으면 동시에 20번 틀려도 모두 "아직 4회"를 읽어 5회 제한을 넘는다.
2. 잠금 시간(`locked_until`) 안이면 429와 남은 초를 돌려준다. 잠금이 지났으면 횟수를 0부터 다시 센다.
3. 비밀번호가 틀리면 횟수 +1, **5회째에 5분 잠금**. 없는 이메일도 똑같이 세고, 없는 계정도 가짜 해시로 비밀번호 검사를 해서 응답 내용·시간으로 가입 여부를 알 수 없게 한다.
4. 맞으면 횟수를 0으로 되돌리고 JWT(60분)를 준다. 토큰 안에 `token_version`이 들어 있다.
5. 로그아웃은 사용자의 `token_version`을 1 올린다 → 이미 발급된 토큰이 전부 무효(모든 기기 로그아웃).

토큰의 role 값은 믿지 않는다. 요청마다 DB의 사용자 role을 다시 읽는다(`security.py`).

## 2. 주문하기 — `services/orders.py: create_order`

장바구니 → 주문은 **하나의 트랜잭션**이다. 중간에 실패하면 전부 되돌아간다.

| 순서 | 하는 일 | 왜 |
|---|---|---|
| ① | 사용자 행 잠금 | 같은 사람이 주문 버튼을 두 번 눌러도 같은 장바구니로 주문 2건이 생기지 않게 |
| ② | 상품 행을 **id 오름차순으로** 잠금 | 두 주문이 상품을 다른 순서로 잠가 서로 기다리는 교착(deadlock) 방지 |
| ③ | 판매중지·재고 부족 검사 → 409 `PRODUCT_UNAVAILABLE` / `OUT_OF_STOCK` | |
| ④ | 금액 계산, 쿠폰 검사(쿠폰 행도 잠금) | 같은 쿠폰 동시 사용 방지 |
| ⑤ | 주문 생성: `PENDING_PAYMENT`, **결제 기한 = 지금 + 5분** | |
| ⑥ | 재고 차감은 `stock = stock - n`을 **SQL에서** 계산 + `CHECK(stock >= 0)` | 파이썬이 읽은 옛 값으로 덮어쓰는 lost update 방지 |
| ⑦ | 재고 원장 `stock_movements`에 `RESERVE -n` 기록 | 나중에 정합성 검사(INT-01)의 기준 |
| ⑧ | 상태 이력 기록, 장바구니 비우기, 커밋 | |

`[취약 모드] stock.unsafe_reservation`을 켜면 ②의 잠금을 빼고 ⑥을 파이썬 값으로 덮어쓴 뒤 300ms 쉰다 → 동시 주문에서 초과 판매가 실제로 난다. 정합성 검사가 이걸 잡는지 확인하는 용도.

## 3. 결제하기 (Mock PG) — `services/payments.py: confirm_payment`

화면의 "결제하기"는 두 번 호출한다.

```mermaid
sequenceDiagram
  participant W as 화면
  participant A as API
  participant M as Mock PG
  W->>A: POST /api/mock-pg/checkout (주문번호, 금액, 시나리오)
  A->>M: READY 거래 생성 → payment_key(mock_...)
  A-->>W: payment_key, 주문번호, 금액  (= 토스 successUrl과 같은 값)
  W->>A: POST /api/payments/confirm + Idempotency-Key
  A->>A: 주문 잠금 → 검사 → PG 승인 → 결제 저장 + 주문 PAID
```

`confirm`의 검사 순서:

1. **Idempotency-Key**(`services/idempotency.py`): 같은 키 + 같은 내용이면 저장된 첫 응답을 그대로 돌려준다(네트워크 재시도해도 결제 1건). 같은 키로 다른 내용이면 422, 첫 요청이 아직 처리 중이면 409.
2. 주문 행 잠금 → 같은 주문에 키가 다른 승인 요청이 와도 한 줄로 선다.
3. 이미 결제됨 409 / 결제할 수 없는 상태 409 / **기한 지남 409 `ORDER_EXPIRED`**.
4. **금액 검사**: 요청 금액 ≠ 서버에 저장된 주문 금액이면 400 `AMOUNT_MISMATCH`. PG를 부르기 전에 막는다.
5. PG 승인 요청.
   - 카드 거절·잔액 부족: 결제를 `ABORTED`로, 주문을 `PAYMENT_FAILED`로 남긴다. 기한 안이면 다시 결제할 수 있다.
   - 잘못된 키 같은 오류: 주문 상태를 바꾸지 않는다.
6. 승인 성공 → 결제 `DONE` + 주문 `PAID`를 한 번에 커밋.
7. **6이 실패하면(돈은 빠졌는데 DB 반영 실패) 즉시 PG에 취소(망취소)를 보낸다.** 망취소마저 실패하면 웹훅·대사가 나중에 복구한다(7·8절).

## 4. 토스 결제 (Sandbox) — 실제 PG

테스트 키라 돈은 오가지 않는다. 카드사 앱 인증은 실제로 거친다.

1. "토스 결제(Sandbox)" 클릭 → 먼저 `POST /orders/{번호}/payment-window`(ORD-05).
   - 기한을 **min(지금+15분, 주문 생성+20분)** 으로 늘린다. 기존 기한보다 줄이지는 않는다.
   - 이미 기한이 지났으면 409 `ORDER_EXPIRED` → 화면은 결제창을 열지 않고 "결제 기한이 지난 주문입니다"만 보여준다. 만료 배치가 재고를 이미 돌려줬을 수 있어서 **만료 주문은 살리지 않는다.**
   - 이유: 5분 기한이 카드사 앱 인증보다 짧아 인증을 마쳤는데 주문이 먼저 만료된 일이 실결제에서 2번 있었다.
2. 토스 SDK 결제창이 열린다. 카드 정보는 토스에만 간다.
   - 구매자가 창을 닫으면 SDK가 오류를 던지고, 화면은 주문 목록을 다시 불러 **늘어난 기한**을 보여준다(12-08 수정 전에는 옛 기한이 남았음).
3. 인증이 끝나면 토스가 `/?toss=success&paymentKey&orderId&amount`로 돌려보낸다 → 화면이 3절과 같은 `confirm`을 부른다. 금액 검사도 같다.
4. 어느 PG 결제인지는 결제키로 고른다(`payments/gateway.py`): `mock_`로 시작하면 Mock PG, 아니면 토스. 그래서 취소·대사도 원래 PG로 간다.

## 5. 취소·환불 — `cancel_payment`, `routers/orders.py`

| 언제 | 동작 |
|---|---|
| 결제 전 주문 취소 | 주문 `CANCELLED`, 예약 재고 복구(`RELEASE +n`), 쿠폰 복구 |
| 결제 후 전체 환불 | 주문 → 결제 순서로 잠금 → PG 취소 → 결제 `CANCELED`, 주문 `CANCELLED`, 재고 복구 |
| 결제 후 부분 환불 | 결제 `PARTIAL_CANCELED`, 주문 `PARTIALLY_CANCELLED`. **금액 기준이라 재고는 안 돌려준다** |
| 남은 금액보다 많이 취소 | PG를 부르기 전에 400 `CANCEL_AMOUNT_EXCEEDS_BALANCE` |
| 출고 준비 이후 | 409 `NOT_CANCELLABLE` |

잠금 순서(주문 → 결제)를 승인·만료 배치와 똑같이 맞춰 교착을 피한다. 재고 복구는 여러 번 불려도 한 번만 된다.

## 6. 결제 기한 만료 — `main.py: _expiry_loop`, `expire_overdue`

- API 프로세스 안에서 **30초마다** 돈다.
- 기한이 지난 결제 전 주문을 잠그되 `SKIP LOCKED` — 사용자가 마침 취소 중인 주문은 건너뛰고 다음 주기에 본다.
- 찾은 주문을 `CANCELLED`(이유 `PAYMENT_EXPIRED`)로 바꾸고 재고·쿠폰을 돌려준다.
- 한 번 실패해도 루프는 계속 돈다.

## 7. 웹훅 — `routers/webhooks.py`

PG가 "결제 상태가 바뀌었다"고 알려주는 요청. **본문은 믿지 않는다.**

1. 서명 검사. Mock PG는 HMAC, 토스는 보안 키 서명 + 전송 시각 ±5분. 서명이 없거나 틀리면 401(12-08부터 토스도 서명 필수). 토스 키가 없으면 503.
2. `event_id`로 `webhook_events`에 저장. **이미 받은 이벤트면 처리하지 않고 받은 횟수만 +1**(중복 웹훅).
3. `sync_from_pg`: 본문 대신 **PG에 결제 상태를 다시 조회**해서 그걸 기준으로 DB를 맞춘다.
   - PG는 `DONE`인데 우리 DB에 결제가 없음 + 주문이 결제 전 + 금액 일치 → 누락된 승인을 반영(`PAID`).
   - PG는 `DONE`인데 주문이 이미 취소됨 → **고아 승인** → 고객 돈을 PG에서 자동 환불.
   - 이미 반영된 상태 → 무시.
4. 처리 결과(`APPLIED / IGNORED / FAILED / DUPLICATE`)를 이벤트에 기록. 실패해도 대사가 다시 처리한다.

토스 실제 웹훅은 개인 개발자 계정에 상점 ID가 없어 받지 못했다(README 한계 참고). 같은 형식 요청으로만 검증했다.

## 8. 대사 (reconcile) — `services/payments.py: reconcile`

웹훅이 안 와도 상태를 맞추는 배치. 관리자 화면 버튼 또는 `POST /api/admin/jobs/reconcile`.

- 주문마다 PG에 "이 주문의 결제 기록"을 물어보고, 각 결제에 7절의 `sync_from_pg`를 적용한다.
- Mock PG는 같은 DB라 전체 주문을 본다. 토스는 외부 API라 **토스 결제가 있는 주문 + 최근 60분 결제 전 주문**만 본다.

## 9. 정합성 검사 — `integrity_report`, `GET /api/qa/integrity`

DB 안의 숫자들이 서로 맞는지 본다. 장애·취약 모드 테스트는 마지막에 항상 이걸 부른다.

| 규칙 | 확인하는 것 |
|---|---|
| INT-01 | 상품 재고 = 재고 원장(`stock_movements`) 합계 |
| INT-02 | 결제된 주문에는 살아 있는 결제가 정확히 1건 (중복 결제 탐지) |
| INT-03 | 결제의 취소 금액 = 취소 기록 합계, 그리고 결제 금액 이하 |
| INT-04 | 결제 금액 = 주문 금액 |
| INT-05 | 주문 상품 금액 = 단가 × 수량 합계 |
| INT-06 | 취소된 주문은 예약 재고가 0 (재고를 안 돌려준 취소 탐지) |
| STATE_MISMATCH | 결제 상태와 주문 상태 조합이 허용 표([04 §3](04_STATE_MACHINE.md))에 있음 |

## 10. 장애 주입 — `faults.py`

관리자 화면 "QA 관리자"에서 켜고 끈다. 테스트가 응답을 가로채는 게 아니라 **서버가 실제로 실패**한다.

| 분류 | 키 | 일어나는 일 |
|---|---|---|
| HTTP | `http.error` / `http.latency` / `http.timeout` | 지정 경로에 오류 응답 / 지연 / 15초 뒤 504 (확률·메서드 지정 가능) |
| 결제 | `payment.decline` | 결제창 시나리오와 상관없이 승인 거절 |
| | `payment.fail_after_approval` | 승인 후 DB 반영 실패 → 망취소(`compensate: false`면 망취소도 생략 → 대사가 복구) |
| | `payment.skip_order_update` | 결제는 저장, 주문 상태는 그대로 → STATE_MISMATCH |
| 웹훅 | `webhook.duplicate` / `drop` / `delay` | 같은 웹훅 3번 / 안 보냄 / 3초 늦게 |
| 취약 모드 | `payment.duplicate_guard_off` | 결제된 주문도 다시 승인 → 중복 결제 |
| | `stock.unsafe_reservation` | 잠금 없는 재고 차감 → 초과 판매 |
| | `vuln.sqli_search` | 검색어를 SQL에 그대로 이어붙임 |
| | `vuln.idor_orders` | 주문 상세에서 주인 확인 생략 |
| | `vuln.no_login_lockout` | 로그인 실패 잠금 끔 |

설정은 DB에 저장하고 프로세스 메모리에 캐시한다(서버 1대 전제). 테스트 fixture가 끝날 때 전부 끈다.

## 11. QA 전용 API — `routers/qa.py`, `routers/qa_setup.py`

`/api/qa/*`는 `APP_ENV`가 운영이면 **라우터 자체를 등록하지 않아** 404, 아니면 `X-QA-Token` 헤더가 맞아야 동작한다(두 겹).

| API | 용도 |
|---|---|
| `POST /reset` | 시드 데이터로 초기화 + 장애 전부 해제 |
| `POST /orders/{번호}/expire-now` | 결제 기한을 1초 전으로 당김(5분 안 기다리고 만료 테스트). 상태는 그대로 |
| `POST /jobs/expire-orders` | 만료 배치를 지금 한 번 실행 |
| `POST /orders/{번호}/transition`, `force-status` | 상태 이동 / 규칙 무시 강제 변경(불일치 재현용) |
| `GET /integrity`, `/stock-movements/{id}`, `/webhook-events`, `/mock-pg/{key}` | 검증용 조회 |
| `qa_setup` (회원·쿠폰·주문·결제 생성) | CommerceQAToolkit 연동용. 실제 주문·결제 경로를 그대로 탄다 |

---

### 한 장 요약: 돈과 재고가 어긋나지 않게 하는 장치

| 위험 | 장치 |
|---|---|
| 같은 결제 두 번 | Idempotency-Key + 주문 행 잠금 + INT-02 |
| 금액 변조 | 서버 주문 금액과 비교, PG 호출 전 거부 |
| 돈은 빠졌는데 주문은 실패 | 망취소 → 웹훅 → 대사 (3단 복구) |
| 초과 판매 | 상품 행 잠금 + SQL 차감 + `CHECK(stock >= 0)` + INT-01 |
| 취소했는데 재고 안 돌아옴 | 원장 기록 + INT-06 |
| 가짜 웹훅 | 서명 검사 + 본문 불신(PG 재조회) |
| 인증 중 주문 만료 | 결제창 열 때 기한 연장(ORD-05) |
