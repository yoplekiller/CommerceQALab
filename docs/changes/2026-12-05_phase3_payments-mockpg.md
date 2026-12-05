# 2026-12-05 · 3단계 결제 (Mock PG)

## 무엇을 했나
- **PG 어댑터**: `payments/base.py`의 `PaymentGateway`(confirm/cancel) + `PgError`. `PG_PROVIDER=mock`이면 `MockPG`. 4단계에서 `TossPG`를 같은 계약으로 추가한다.
- **Mock PG**: 토스와 같은 흐름 — 결제창 인증(`/api/mock-pg/checkout` → `payment_key`) → 승인 → 취소. PG 쪽 데이터는 `mock_pg_transactions`로 분리하고 **별도 DB 세션**을 써서 외부 시스템처럼 동작(우리 트랜잭션이 롤백돼도 PG 승인은 남음 → 망취소가 필요한 이유를 그대로 재현). PG도 인증 금액·취소 잔액을 자체 검증(2차 방어).
- **승인** (`services/payments.py`): 주문 행 잠금 → 상태·기한·**금액 검증(PG 호출 전)** → PG 승인 → 결제 DONE + 주문 PAID. 거절이면 ABORTED + `PAYMENT_FAILED`(재결제 가능). DB 반영 실패 시 **망취소**.
- **멱등성** (`services/idempotency.py`): `Idempotency-Key` 필수. 처리 중 행을 먼저 커밋 → 결과(실패 포함) 저장 → 같은 키는 재생.
- **취소**: 전체/부분(금액 기준), 잔액 초과 거부, 출고 준비 이후 거부, 주인 또는 관리자. 전체 취소 시 재고 복구.
- **정합성 검사**: INT-02·03·04 + 결제↔주문 상태 매핑(`STATE_MISMATCH`) 추가 → INT-01~06 전부.
- **마이그레이션** `0002` — 데이터가 있는 DB에서 0001→0002 업그레이드 확인.
- **화면**: 주문내역에 Mock PG 시나리오 선택 + 결제하기 + 결제 취소(환불).
- **테스트**: API 180 → 210, UI 7 → 9.

## 뮤테이션 확인 — 테스트가 진짜 막고 있는지
서버의 금액 검증(`if amount != order.total_amount`)을 일부러 끄고 `test_amount_tampering_rejected_before_pg` 실행:

| 변조 방식 | 서버 검증 OFF 결과 |
|---|---|
| 정상 인증(89,000) 후 승인 요청만 100원 | PG가 `INVALID_REQUEST`로 막음 (2차 방어 동작) |
| **결제창 단계부터 100원** | **89,000원 주문이 100원에 `DONE`** ❌ |
| 89,000 → 89,001 | PG가 막음 |

→ PG의 금액 비교는 "인증 금액 = 승인 금액"만 본다. 결제창부터 변조하면 둘이 일치해서 통과한다. **주문 금액을 아는 건 우리 서버뿐이라 서버 검증이 유일한 방어선**이다. 검증 복구 후 3건 모두 통과.

## 핵심 설계

**두 겹의 중복 방지**
| 상황 | 막는 장치 |
|---|---|
| 같은 버튼 연타·네트워크 재시도 (같은 키) | Idempotency 행 UNIQUE → 처리 중 409 / 완료 후 재생 |
| 다른 탭에서 각각 결제 (다른 키) | 주문 행 `FOR UPDATE` → 두 번째는 `ALREADY_PAID` |

**실패 응답도 저장하는 이유**: 거절된 요청을 같은 키로 다시 보내면 새 승인을 시도하지 않고 같은 거절을 돌려준다. 재결제는 사용자가 새로 '결제하기'를 눌러 새 키로 한다.

**잠금 순서**: 주문 → 결제. 승인·취소·만료 배치 모두 같은 순서라 교착이 생기지 않는다.

**잘못된 payment_key**(다른 주문 것 등)는 `PG_ERROR`로 응답하고 주문 상태를 바꾸지 않는다. 고객 결제수단 문제(거절·잔액 부족)만 `PAYMENT_FAILED`로 기록한다.

## 검증 포인트

| 테스트 | 확인 내용 |
|---|---|
| `test_amount_tampering_rejected_before_pg` (3) | 변조 3종 → `AMOUNT_MISMATCH`, 결제 기록 없음, 이후 정상 금액 결제 가능 |
| `test_declined_payment_then_retry_succeeds` (2) | 거절 → `PAYMENT_FAILED` + ABORTED 기록 → 재결제 → 이력 3단계 순서 |
| `test_same_idempotency_key_replays_response` | 응답 동일 + `Idempotent-Replayed` 헤더 + 결제 1건 |
| `test_declined_result_is_also_replayed` | 실패도 재생, 결제 시도 1건 |
| `test_concurrent_confirm_same_key_single_payment` | 같은 키 6개 동시 → 200 + 409(`IN_PROGRESS`)만, 결제 1건 |
| `test_concurrent_confirm_different_keys_single_payment` | 결제창 5개 동시 승인 → 200×1, `ALREADY_PAID`×4 |
| `test_payment_vs_expiry_race` | 기한 지난 주문의 승인 vs 만료 배치 동시 → 승인 거절, 재고 복구, 정합성 OK |
| `test_partial_cancels_then_rest` | 30,000 → 9,000 → 나머지: 상태·잔액이 단계마다 정확 |
| `test_partial_cancel_boundary_exact_balance` | 잔액+1 거부(detail), 잔액과 같으면 전체 취소 |
| `test_concurrent_partial_cancels_cannot_exceed_balance` | 89,000원에 50,000 취소 4개 동시 → 1건만 성공, 취소 합계 = cancelled_amount |
| `test_integrity_detects_state_mismatch` | 결제 DONE인데 주문을 강제로 CANCELLED → 검사기가 `STATE_MISMATCH`·`INT-06`을 **실제로 보고** (검사기 자체 검증) |

## 사용자 검증 포인트
[07_AI_USER_BOUNDARY.md](../07_AI_USER_BOUNDARY.md) 3단계 체크리스트.

## 면접 예상 질문
- **Q. 결제 금액 변조를 어떻게 막았나? PG가 검증해주지 않나?**
  A. PG는 "결제창에서 인증된 금액 = 승인 요청 금액"만 비교한다. 공격자가 결제창부터 100원으로 열면 둘이 일치해서 PG는 통과시킨다. 그래서 서버에 저장된 주문 금액과 비교하는 검증을 PG 호출 전에 둔다. 실제로 이 검증을 끄고 테스트를 돌려 89,000원 주문이 100원에 결제 완료되는 걸 확인했다.
- **Q. 멱등성 키만 있으면 중복 결제가 완전히 막히나?**
  A. 아니다. 키는 "같은 요청의 재시도"만 막는다. 사용자가 탭 두 개에서 각각 결제하면 키가 다르다. 그래서 주문 행 잠금으로 주문당 결제 1건을 따로 보장하고, 두 경우를 각각 동시성 테스트로 검증한다.
- **Q. PG 승인은 성공했는데 DB 저장이 실패하면?**
  A. 고객 돈은 빠져나갔는데 주문은 결제 전 상태가 된다. 그래서 DB 반영 실패 시 즉시 PG에 승인 취소(망취소)를 요청한다. 망취소마저 실패하면 로그를 남기고 대사(reconciliation)로 처리해야 하는데, 4단계 웹훅과 정합성 검사가 그 역할이다. 실패를 일으키는 장치는 5단계 장애 주입에서 만들어 이 흐름을 자동 테스트할 계획이다.
- **Q. Mock PG를 왜 별도 세션으로 만들었나?**
  A. 같은 트랜잭션이면 우리 DB가 롤백될 때 PG 승인도 같이 사라져서, 실제로 가장 위험한 "PG는 성공, 우리는 실패" 상황을 재현할 수 없다. 외부 시스템처럼 분리해야 테스트가 현실과 같아진다.
- **Q. 정합성 검사기가 맞게 동작하는지는 어떻게 아나?**
  A. 검사기도 코드라 틀릴 수 있다. 일부러 불일치를 만들고(결제 DONE + 주문 CANCELLED) 검사기가 그걸 보고하는지 테스트한다. 항상 `ok`만 나오는 검사기는 쓸모가 없다.
