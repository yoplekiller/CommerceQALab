# 2026-12-06 7단계 연동·정리

## 상태
| 항목 | 상태 | 검증 |
|---|---|---|
| QA 데이터 셋업 API (QA-08) `backend/app/routers/qa_setup.py` | ✅ 구현 | `tests/api/test_qa_setup.py` 13개 통과 + 뮤테이션 1건(환불을 상태 전이로 바꾸면 2개 실패) |
| CommerceQAToolkit target 연결 `integrations/commerce-qa-toolkit/commerce-qa-lab.yaml` | ✅ 데모 1회 | `target check` 전부 OK(배송비만 미사용), 쿠폰 주문→배송완료 3건·환불 1건·배송중 2건·재고 0 설정, 직후 정합성 검사 ok |
| DefectLens 내보내기 `tests/e2e/specs/defectlens-export.spec.ts` | ✅ 2케이스 | E2E 2개 통과, 출력 `exports/defectlens/`(gitignore), DefectLens parseTicket(읽기만, 복사본 실행)으로 제목·절차·기대·실제 전부 분리 확인 |
| 요구사항 추적 `integrations/autotc/traceability.py matrix` → `docs/TRACEABILITY.md` | ✅ | 요구사항 50 / 테스트 연결 없음 2(CART-05=CPN 참조행, SEC-07=CI 스캔으로 검증) |
| AutoTC 입력 기획서 `spec` → `integrations/autotc/spec_commerce_qa_lab.md` (ORD·STK·CPN·PAY 18개) | ✅ | — |
| AutoTC 실행 + `compare` | ✅ | AutoTC 1회(4분 41초, TC 25개) `AutoTC/reports/tc_SPEC-CQL-01_20261206_024846.json` → `docs/autotc/compare_tc_SPEC-CQL-01_20261206_024846.md`. 매핑 확실 7 / 불확실 3, 연결 못 한 TC 17 → **5** (아래 매핑 기준 수정) |
| 전체 회귀(API 전체 + E2E 전체) | ✅ | 깨끗한 스택에서 API **450 passed**(4분), Playwright **19 passed** |
| README·로드맵·05_API_SPEC·07 체크리스트 갱신, 커밋 | ✅ | |

## 발견·판단 기록
- **Lab과 Toolkit 구조 불일치**: Toolkit 어댑터는 고정 헤더 + 본문 user_id 방식, Lab은 회원별 JWT + 장바구니 방식 → Toolkit은 수정하지 않고 Lab에 QA 토큰용 셋업 API를 둠. 지름길 없이 실제 서비스 함수(create_order → Mock PG → confirm_payment)를 거치게 해서 장애 주입·쿠폰·재고 규칙이 그대로 적용됨(테스트로 확인).
- **환불 경로를 따로 둔 이유**: `qa/transition`으로 PAID→CANCELLED를 하면 결제가 DONE으로 남아 STATE_MISMATCH가 됨(`test_why_refund_endpoint_exists`).
- **공개 가입은 `.local` 이메일 거부**(EmailStr) → Toolkit이 만드는 `qa+xxx@test.local`을 받으려고 QA 회원 생성은 형식만 검사. 비밀번호는 로컬 전용 고정값 `QaUser1234`. `.local` 회원은 로그인 API가 EmailStr로 거부해 화면 로그인 불가, 일반 도메인 회원은 로그인됨(2026-12-06 curl로 확인). **정정**: 처음 README·05·07에 '무작위 비밀번호'라고 잘못 썼다가 공개 전 비밀값 검사 중 코드와 대조해 고침.
- **내 오판**: `payment.skip_order_update`만 켜면 상태 불일치 화면이 나올 거라 봤는데, Mock PG 웹훅이 곧바로 고쳐서 불일치가 남지 않음 → `webhook.drop`을 같이 켜야 함(5단계 API 테스트와 같은 조합). 결제 응답 전에 스크린샷을 찍던 문제도 같이 고침.
- **스크린샷을 눈으로 보고 찾은 것**: 장애 화면에서 상단 안내는 "결제가 완료되었습니다", 주문 배지는 "결제 대기"로 서로 모순 → 고객이 다시 결제하거나 취소할 위험. 단언으로 고정하고 티켓 실제 결과에 적음.

- **AutoTC 매핑 기준 수정 (내 처음 설계가 틀림)**: 처음엔 `difflib.SequenceMatcher` 점수 0.55 이상을 '확실'로 봤고, 후보를 요구사항 문서 전체(50개)로 잡았다. 실제 결과: 확실 3 / 불확실 7, TC 25개 중 17개 연결 실패. 원인 두 가지 — ① 기획서에 넣지도 않은 CART-03 등이 후보로 걸림(REQ-7·8·9가 전부 CART-03) ② SequenceMatcher는 어순이 바뀐 한국어에 약함(Idempotency 요구사항이 PAY-03과 0.33).
  - 확인 방법: 10건을 원문과 하나씩 대조해 정답을 정한 뒤 방식별 1순위를 비교. 후보를 기획서 18개로 좁히면 SequenceMatcher·Dice 둘 다 1순위 10/10 정답.
  - 바꾼 기준: 글자 2-gram Dice, 1순위 ≥ 0.30 **그리고** 2순위의 1.5배 이상. 정답인데도 점수가 0.17~0.20인 3건(REQ-7·8·9)은 일부러 '불확실'로 남김 — LLM이 문장을 크게 바꾼 경우라 자동으로 확정하면 틀린 매핑도 확정될 수 있음. 불확실 TC에는 후보 ID를 같이 표시.
  - 한계: 기준값은 실행 1회 10건으로 정함 → 과적합 가능. 다음 AutoTC 실행 때 재확인.
- **AutoTC가 ID를 지우는 이유**: AutoTC는 기획서를 LLM '요구사항 분석' 단계에서 REQ-N으로 다시 쓰고 `original_text`에 그 재작성본을 넣는다(`AutoTC/src/traceability.py parse_requirements`). `[ORD-01]` 표기는 그 단계에서 사라지고, 18개가 10개로 합쳐짐(REQ-5 하나에 CPN-01~04). AutoTC는 다른 브랜치 작업 중이라 고치지 않음 — AutoTC 쪽 개선 후보: 원래 ID 보존.
- **AutoTC TC 내용 — AI가 본 틀린 후보(채점 아님, 사용자 확인 필요)**:
  - TC_012 "동일 웹훅 이벤트 중복 도착 시 400" — 기획(PAY-05)은 "중복이 와도 한 번만 반영". Lab도 에러 없이 `IGNORED/ALREADY_APPLIED`로 처리(`test_duplicate_webhooks_processed_once`). AutoTC가 서명 실패와 중복을 REQ-8 하나로 합치며 생긴 오류로 보임.
  - TC_016 "최소 허용 금액보다 1센트 낮은 경우" — 기획은 원화 정수, 최소 결제 금액 규칙 없음 → 창작.
  - REQ-3의 "400/422" 상태코드도 기획에 없는 내용.
- **AutoTC가 놓친 요구사항**: 18개 중 12개(CPN-01·02·03·05, ORD-03·04, PAY-01·04·05·07, STK-01·02)에 확실 매핑된 TC 0개 — 모두 Lab 자동 테스트는 있음. 불확실 3건을 맞다고 치면 9개.

- **첫 GitHub CI에서 Bandit 실패 (내 누락)**: 7단계 회귀에서 pytest·Playwright만 돌리고 Bandit을 로컬에서 안 돌렸다. CI가 `qa_setup.py`의 `QA_USER_PASSWORD = "QaUser1234"`를 B105(Low)로 잡음.
  | 규칙 | 위치 | 판단 | 처리 |
  |---|---|---|---|
  | B105 하드코딩 비밀번호 | `routers/qa_setup.py` QA 셋업 회원 비밀번호 | 로컬 QA 전용. production에선 라우터 미등록(`main.py`), QA 토큰도 필수. 6단계 `config.py` JWT 기본값과 같은 근거 | 윗줄에 근거 주석 + `nosec B105` (설명을 nosec 뒤에 쓰면 Bandit이 단어를 검사 ID로 읽어 경고) |
  - 교훈: 단계 마무리 회귀에 CI의 보안 스캔(Bandit)까지 로컬에서 포함할 것.

## 사용자 검증 포인트
- [ ] DefectLens에서 `exports/defectlens/payment-state-mismatch/` 두 이미지를 비교 모드로 열고, meta.json의 ignore_regions(주문번호·안내 문구·결제 기한)를 무시 영역으로 지정했을 때 배지·버튼 차이만 남는지
- [ ] ticket.txt를 DefectLens "본문에서 칸 채우기"에 붙여넣기
- [ ] 안내 문구·배지 모순을 UX 결함으로 볼지(장애 시에만 나오지만 실제 PG 지연에서도 날 수 있음)
- [ ] AutoTC 불확실 매핑 3건 확인(REQ-7→STK-01, REQ-8→PAY-05, REQ-9→ORD-04)
- [ ] AutoTC TC 25개 채점(위 틀린 후보 포함)

## 면접 질문 대비
- "LLM이 만든 TC를 요구사항에 어떻게 연결했나?" → ID를 붙여 넣었지만 LLM이 지움 → 문장 유사도로 되찾되, 점수와 2순위 차이를 같이 남기고 낮은 건 사람 확인으로 돌림. 처음 기준(전체 후보 + SequenceMatcher 0.55)이 17/25 연결 실패를 낸 걸 원문 대조로 원인 분리.
- "외부 도구가 구조가 다른 서비스에 어떻게 붙나?" → 도구를 고치지 않고 서비스에 QA 토큰용 셋업 API를 두되, 실제 주문·결제 함수를 거쳐 규칙을 우회하지 않게 함(정합성 검사로 확인).
