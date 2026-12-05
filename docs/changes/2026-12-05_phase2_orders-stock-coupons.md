# 2026-12-05 · 2단계 주문 · 재고 · 쿠폰

## 사용자 결정
- 결제 대기 만료: **5분** (테스트 환경 기준, `ORDER_PAYMENT_TTL_SECONDS`로 변경 가능)
- 쿠폰: **주문 1건에 1장, 중복 적용 불가**

## 무엇을 했나
- **Alembic 도입**: `0001_initial_schema_phase1_phase2` (9개 테이블 + CHECK/UNIQUE 제약). 컨테이너 시작 시 `alembic upgrade head`. QA 초기화는 이제 `DROP/CREATE` 대신 `TRUNCATE ... RESTART IDENTITY`.
  - ⚠️ 1단계로 만든 로컬 DB 볼륨은 Alembic 이력이 없어 `docker compose down -v` 후 다시 띄워야 한다.
- **주문**: 장바구니 → `PENDING_PAYMENT` + 재고 예약 + 쿠폰 사용 + 장바구니 비우기를 한 트랜잭션으로. 내 주문 목록·상세(상태 이력), 결제 전 취소.
- **상태 머신**: `services/orders.py`의 `ALLOWED` 표 + `transition()` 단일 입구. `CANCELLED` 시 남은 예약 재고 복구, 결제 전이면 쿠폰 복구.
- **결제 만료**: 30초 주기 백그라운드 작업 + QA API로 즉시 실행. `FOR UPDATE SKIP LOCKED`.
- **쿠폰**: 정액/정률(상한·원 단위 절사)/최소금액/만료/사용자당 1회/선착순 수량.
- **재고 원장**: `INITIAL`/`RESERVE`/`RELEASE`/`ADJUST`. 관리자 재고 조정.
- **관리자**: 주문 목록, 배송 상태 변경(배송 단계만).
- **QA API**: 정합성 검사(INT-01·05·06), 상태 전이(결제 대용), 강제 상태(테스트 준비), 즉시 만료.
- **화면**: 장바구니 쿠폰 적용·주문하기(연타 방지), 주문내역(상태 배지·취소).
- **테스트**: API 72 → 180, UI 4 → 7.

## 발견하고 고친 버그: 동시 주문 초과 판매 (중요)

| 항목 | 내용 |
|---|---|
| 발견 | `test_no_overselling_under_concurrent_orders` — 재고 3개 상품에 10명이 동시에 주문 → **3건 넘게 성공** |
| 원인 | 장바구니 조회 시 `CartItem.product`가 joined 로딩으로 세션에 `Product`를 올려둠 → 이후 `SELECT ... FOR UPDATE`로 잠가도 SQLAlchemy는 **이미 세션에 있는 객체를 DB 값으로 갱신하지 않음**(identity map) → 잠그기 전의 오래된 `stock`으로 검사하고, `stock = 오래된값 - n`을 그대로 덮어씀(lost update). 결과가 음수가 아니라 CHECK 제약도 못 잡음 |
| 수정 | ① 잠금 쿼리에 `execution_options(populate_existing=True)` — 잠근 뒤 최신 값으로 덮어씀 ② 차감을 `p.stock = Product.stock - n`(SQL `stock = stock - n`)으로 바꿔 파이썬 쪽 값이 오래돼도 lost update가 안 나게 이중 방어. 원장 복구·쿠폰 카운트·관리자 조정·주문 잠금에도 동일 적용 |
| 검증 | 수정 전 실패 → 수정 후 통과, 동시성 테스트 4개 5회 반복 전부 통과, 정합성 검사 `ok` |

**교훈**: "행 잠금을 걸었다"와 "잠근 값을 읽었다"는 다르다. ORM 캐시가 잠금 이전 값을 들고 있을 수 있다. 코드 리뷰로는 놓치기 쉽고, **실제 병렬 요청 + 정합성 검사**가 있어야 드러난다.

## 핵심 코드

**같은 사용자 동시 주문 직렬화** — 사용자 행을 먼저 잠근다. 없으면 두 요청이 같은 장바구니를 읽어 주문 2건이 생긴다.
```python
db.execute(select(User.id).where(User.id == user.id).with_for_update())
```

**교착 방지** — 여러 상품을 잠글 때 항상 id 오름차순.

**재고 복구는 원장 기준** — `RESERVE + RELEASE` 합계가 음수인 만큼만 돌려줘서 여러 번 불려도 한 번만 복구된다.

**만료 vs 사용자 취소 경합** — 둘 다 주문 행을 `FOR UPDATE`로 잠그고 상태를 다시 확인. 배치는 `SKIP LOCKED`로 잠긴 주문을 건너뛴다.

## 검증 포인트

| 테스트 | 확인 내용 |
|---|---|
| `test_transition_table` (64) | 8×8 모든 칸: 허용 → 200·상태 변경 / 거부 → 409·`detail.from/to`·상태 불변. 표는 테스트에 따로 적음 |
| `test_no_overselling_under_concurrent_orders` | 10명 동시 → 정확히 201×3, 409×7, 재고 0, 정합성 OK |
| `test_double_submit_creates_single_order` | 같은 사용자 5번 동시 → 201×1, 400(`CART_EMPTY`)×4 |
| `test_cancel_and_expiry_race_releases_stock_once` | 취소 3 + 만료 배치 3 동시 → 재고 정확히 1번 복구 |
| `test_limited_coupon_concurrent_use_only_one_wins` | 선착순 1명 쿠폰 6명 동시 → 201×1, `COUPON_EXHAUSTED`×5 |
| `test_min_order_amount_boundary` | 49,000원 거부(detail에 기준·현재 금액) / 50,000원 허용 |
| `test_stock_reduced_after_cart_blocks_order` | 담은 뒤 재고 감소 → 409, 재고·장바구니 그대로 |
| `test_coupon_restored_when_cancelled_before_payment` | 사용자 취소·만료 두 경로 모두 쿠폰 복구 |
| `test_coupon_not_restored_when_cancelled_after_payment` | 결제 후 취소는 복구 안 함 |
| `test_idor_other_users_order_is_not_found` | 남의 주문 조회·취소 404, 원래 주문 불변 |

## 사용자 검증 포인트
[07_AI_USER_BOUNDARY.md](../07_AI_USER_BOUNDARY.md) 2단계 체크리스트.

## 면접 예상 질문
- **Q. 재고 동시성을 어떻게 보장했나?**
  A. 주문 생성 트랜잭션에서 상품 행을 id 순서로 `SELECT FOR UPDATE` 잠그고, 차감은 SQL `stock = stock - n`, 최후 방어선으로 `CHECK(stock >= 0)`. 그리고 10명 동시 주문 테스트로 결과 개수·재고·원장 합계를 함께 검증한다. 실제로 이 테스트가 ORM 캐시 때문에 잠금이 무력화되는 버그를 잡았다.
- **Q. 낙관적 락(version 컬럼)은 왜 안 썼나?**
  A. 한정 수량 상품처럼 경합이 많은 경우 낙관적 락은 재시도가 폭증한다. 주문 트랜잭션이 짧아서 비관적 락이 더 단순하고 결과가 결정적이다. 경합이 적은 곳(예: 프로필 수정)이면 낙관적 락을 고려한다.
- **Q. 장바구니 단계에서 이미 재고를 검사했는데 주문에서 또 검사하는 이유는?**
  A. 장바구니 검사는 안내용이고 시간이 지나면 재고가 바뀐다. 보장은 주문 시점의 잠금에서만 가능하다. 이 시나리오를 `test_stock_reduced_after_cart_blocks_order`로 검증한다.
- **Q. 상태 전이를 64칸 전부 테스트한 이유는?**
  A. 상태 머신 버그는 "허용하면 안 되는 전이"에서 주로 난다(예: 배송 중 취소). 허용 13칸만 보면 51칸의 거부 규칙이 검증되지 않는다. 구현의 표를 import하지 않고 문서의 표를 따로 적어서, 구현과 문서가 어긋나면 테스트가 깨지게 했다.
- **Q. 결제 기한 만료와 사용자 취소가 동시에 일어나면?**
  A. 둘 다 주문 행을 잠그고 상태를 다시 확인하므로 하나만 성공한다. 재고 복구는 원장 기준(남은 예약분만)이라 두 번 불려도 한 번만 복구된다. 경합 테스트로 확인했다.
