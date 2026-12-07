# 2026-12-07 4단계 토스페이먼츠 Sandbox 연동

## 상태
| 항목 | 상태 | 검증 |
|---|---|---|
| `backend/app/payments/toss_pg.py` TossPG (승인·취소·조회·주문번호 조회, Basic 인증, 모든 POST에 Idempotency-Key) | ✅ | 단위 테스트 `backend/tests/test_toss_pg.py` 14개 (가짜 HTTP) |
| `backend/app/payments/gateway.py` PG 선택 — 기존 결제는 결제키/결제 기록의 PG로, 대사는 두 PG 모두 | ✅ | API 회귀 전체 |
| `GET /api/payments/config` (토스 클라이언트 키만 공개, 시크릿 키 절대 미노출) | ✅ | `test_toss_sandbox.py` |
| `POST /api/webhooks/toss` (서명 오면 검증 + 5분 시각 검사, 본문 불신·토스 재조회, 본문 해시로 중복 제거) | ✅ 우리가 보낸 요청으로만 | `test_toss_sandbox.py` 4개. **토스가 실제로 보낸 웹훅은 받지 못함** — ngrok으로 열고 등록까지 했으나 개인 개발자 키(MID 없음)라 토스가 보내지 않음(아래 '실제 토스 웹훅 수신 시도') |
| 화면: 주문내역 "토스 결제(Sandbox)" 버튼 → SDK v2 결제창 → successUrl 복귀 → 서버 승인 | ✅ | 브라우저 실결제 1건 (아래) |
| nginx CSP·COEP 조정 | ✅ | `test_security_headers.py`에 허용 도메인 고정 단언 추가 |
| 전체 회귀 | ✅ | API **461 passed**(토스 Sandbox 실제 호출 10개 포함), Playwright **19 passed**, 단위 15 passed (2026-12-07). 토스 키 없는 조건(CI와 동일)에서도 API 454 passed·9 skipped, E2E 19 passed |

## 공식 문서 재확인 (2026-12-07, docs.tosspayments.com)
- 승인 `POST /v1/payments/confirm {paymentKey, orderId, amount}`, 취소 `POST /v1/payments/{paymentKey}/cancel {cancelReason, cancelAmount?}`, 조회 `GET /v1/payments/{paymentKey}`·`/v1/payments/orders/{orderId}`.
- 인증: `Basic base64("시크릿키:")` — 콜론 필수. 멱등키 `Idempotency-Key`: 모든 POST, 최대 300자, 15일 유효.
- 키: `test_ck_/test_sk_` = API 개별 연동 키(결제창 SDK v2), `test_gck_` = 결제위젯 키(이 구현과 다름). 64자리 '보안 키' = 웹훅 서명 검증용.
- orderId 6~64자 `[A-Za-z0-9-_=]` → 우리 `ORD-YYYYMMDD-XXXXXXXXXX`(23자) 그대로 사용 가능.
- 결제 인증 후 10분 안에 승인 API를 부르지 않으면 만료.
- 웹훅 `PAYMENT_STATUS_CHANGED` 본문엔 eventId가 없음 → 재전송 본문이 같다는 점을 이용해 본문 SHA-256을 이벤트 ID로 씀.

## 브라우저 실결제 (2026-12-07, 사용자 + Claude, Chrome)
| 단계 | 우리 서버 | 토스 Sandbox(직접 조회) |
|---|---|---|
| 결제창 → 현대카드 인증 → 복귀 → 승인 | TOSS · DONE · 21,000원, 주문 PAID | `DONE` 21,000원 |
| 부분 취소 5,000원 | PARTIAL_CANCELED, 잔액 16,000 | cancels[0] 5,000 `DONE` |
| 잔액 초과 취소 20,000원 | 400 `CANCEL_AMOUNT_EXCEEDS_BALANCE` (토스 호출 전 차단) | 호출 없음 |
| 나머지 전체 취소 | CANCELED, 잔액 0, 주문 CANCELLED | cancels[1] 16,000 `DONE`, balance 0 |
| 정합성 검사 / 대사 | ok / 고칠 것 0건 | — |
- 테스트 키라 실제 청구 없음. 카드사 인증 화면은 테스트 환경에서도 **실제 카드사 앱 인증**이 필요했음(신한 SOL은 앱 인증 없이 '결제완료' → "결제 내역 없음"). 그래서 인증 단계는 사용자가 휴대폰으로 진행.
- 처음 2번은 5분 결제 기한 안에 인증이 끝나지 않아 주문이 만료됨(토스 조회 결과 `READY`). 실무 dev에서도 "결제 기한 < 카드사 인증 시간"이면 같은 일이 생김 → 아래 '남은 일'.

## 발견·판단 기록
- **문서와 실제 응답 차이**: 없는 결제키로 승인하면 문서상 예상한 `NOT_FOUND_PAYMENT`가 아니라 **`NOT_FOUND_PAYMENT_SESSION`** (실측). 테스트를 실측값으로 고정. 조회 API는 `NOT_FOUND_PAYMENT`를 돌려줌(curl 확인).
- **부분 취소 두 번으로 잔액 0이 돼도 토스 상태는 `PARTIAL_CANCELED`** (실측). Mock PG는 이 경우 CANCELED로 바꿈 → 상태 이름이 PG마다 다름. 우리 `sync_from_pg`는 상태 이름이 아니라 취소 금액으로 비교해서 대사가 0건으로 일치함. 상태 이름으로 비교하도록 바꾸면 거짓 불일치가 난다는 점을 기록.
- **보안 헤더 충돌**: 6단계 `Cross-Origin-Embedder-Policy: require-corp`가 토스 SDK를 막음 — SDK 응답에 `Cross-Origin-Resource-Policy` 헤더가 없음(curl 확인). COEP는 빼고(교차 출처 격리 기능을 쓰지 않음), CSP는 `script-src`에 `https://js.tosspayments.com` 하나, `frame-src`/`connect-src`/`form-action`에 `https://*.tosspayments.com`만 추가. 범위가 넓어지지 않게 보안 헤더 테스트에 정확한 목록을 단언. 결제창이 CSP 위반 없이 열리는 것은 Chrome에서 확인.
- **자동 테스트가 잡은 것**: 6단계 OpenAPI 접근제어 매트릭스가 새 `/api/webhooks/toss`를 '인증 없는 엔드포인트'로 바로 실패시킴 → 공개 목록에 근거와 함께 추가(서명 + 재조회).
- **대사 성능 (내가 처음 짠 코드의 문제)**: 처음엔 토스 대사도 Mock처럼 '모든 주문'을 조회 → 주문 수만큼 외부 API 호출. 토스 결제 기록이 있는 주문 + 최근 60분 결제 전 주문으로 좁힘(`toss_reconcile_targets`).
- **PG 선택 방식**: 전역 `PG_PROVIDER` 하나로 고르면 토스로 바꾸는 순간 Mock으로 만든 기존 결제를 취소·대사 못 함 → 결제키(`mock_` 접두)·결제 기록의 provider로 고름. 장애 주입 시나리오는 계속 Mock으로.
- **승인 응답도 확인**: 토스 응답의 금액·주문번호·상태가 우리 요청과 다르면 반영하지 않음(`APPROVAL_MISMATCH`, 단위 테스트).
- **취소 멱등키**: `cancel-{paymentKey}-{취소 전 잔액}-{금액}` — 같은 취소 재시도는 같은 키, 다음 부분 취소는 잔액이 달라 새 키.
- **AI가 만든 것 중 확인 안 된 가정**: 결제 상태 웹훅에 서명 헤더가 오는지 문서로 확정하지 못함 → 헤더가 오면 검증·틀리면 401, 없으면 받되 토스 재조회로만 반영(본문 불신). 실제 토스 웹훅 수신은 미검증.

- **CI가 잡은 버그 (첫 push `dabb20c` 실패)**: 토스 키가 없는 CI에서 `test_sqli_path_params` 12개 실패 — 없는 결제키 취소가 404가 아니라 400 `TOSS_NOT_CONFIGURED`. 원인: PG를 **고르는 시점**에 '토스 미설정' 오류를 내서 결제 존재·소유자 검사보다 먼저 실패. 키가 있는 로컬에선 안 보였음. 수정: 미설정 토스는 **호출할 때** 실패하는 객체로 바꿈(`UnconfiguredTossPG`) → 검사 순서 원래대로. 재발 방지 테스트: 단위 1개 + 키 없을 때만 도는 API 2개. 교훈: 설정 유무로 동작이 갈리면 두 조건 모두 로컬에서 돌려봐야 함.
- **ZAP이 COEP 제거를 경고(WARN-NEW 90004)**: 의도한 변경이라 `.zap/rules.tsv`에 근거와 함께 IGNORE 추가.

## 사용자 검증 포인트
- [x] 브라우저에서 토스 결제창 → 카드 인증 → 결제 완료 (2026-12-07, 현대카드)
- [ ] 결제창에서 '닫기' 했을 때 화면 안내 문구가 적절한지
- [x] (선택) ngrok으로 공개 URL을 열고 개발자센터에 웹훅 등록 → 실제 토스 웹훅 수신 시도 (2026-12-07, **수신 0건** — 아래)

## 실제 토스 웹훅 수신 시도 (2026-12-07 밤)
- 방법: `ngrok http 8000 --traffic-policy-file scripts/ngrok-toss-webhook.yml` — 외부엔 `POST /api/webhooks/toss`만 열고 나머지는 404(QA 토큰을 붙여도 `/api/qa/*` 404 확인). 취약 모드·장애 주입 14종 전부 꺼짐 확인 후 시작. 개발자센터 '테스트' 환경에 `PAYMENT_STATUS_CHANGED` 등록.
- 결과: 카드 결제 21,000원 승인(23:34) → 전액 취소. 우리 DB `CANCELED/CANCELLED`, 토스 조회 `CANCELED`·취소 1건으로 일치. **그러나 웹훅은 승인·취소 모두 0건** — ngrok 인스펙터에도, 개발자센터 '전송 기록'에도 없음(터널에서 막힌 게 아니라 토스가 보내지 않음).
- 원인(근거 있는 추정): 토스 조회 결과 이 결제의 `mId`는 `tvivarepublica`(토스 공용 테스트 상점), 개발자센터 웹훅 화면의 MID는 **공백**(상점 계약 없는 개인 개발자 계정). 토스 문서: "웹훅은 상점아이디(MID)별로 설정, 각 MID로 전송". → 등록한 웹훅과 결제 상점이 연결되지 않음. 토스 확인 답변은 아님.
- 결론: **개인 개발자 테스트 키로는 실제 토스 웹훅을 받을 수 없음**(상점 계약 필요). 받지 못하는 환경 자체가, 웹훅을 보조 수단으로 두고 승인 시 재조회 + 대사 배치를 주 안전장치로 둔 설계의 근거가 됨 — 실제로 이번 결제·취소는 웹훅 없이 정합성 0건.
- 문서로 새로 안 것: 토스 가이드는 "모든 웹훅 이벤트에 서명 헤더가 있다"고 함. 지금 코드는 헤더가 없어도 받는다(본문 불신·재조회만). **서명 필수로 바꿀지는 보안 결정이라 사용자 확인 대기** — 바꾸면 위조 요청이 재조회 API 호출을 유발하는 경로도 닫힘.
- 정리: 터널 종료 확인. 개발자센터 웹훅 등록은 남겨도 해가 없음(죽은 URL) — 지우는 건 사용자 선택.

## 남은 일
- 실제 토스 웹훅 수신 — 상점 계약 없이는 불가(위). 같은 형식으로 우리가 보낸 요청으로만 검증된 상태 유지.
- 토스 웹훅 서명 헤더 필수화 여부(사용자 결정).
- 결제 기한 5분 < 카드사 앱 인증 시간 문제: 토스는 인증 후 10분 안에 승인하면 되는데 우리 주문은 5분에 만료 → 결제창을 연 뒤 만료되면 사용자가 인증까지 마치고도 결제 실패. 결제창을 열 때 기한 연장 또는 만료 직전 결제창 열기 차단 중 선택 필요(사용자 결정).
- E2E에 토스 결제창 자동화는 넣지 않음(카드사 앱 인증 필요) — 결제창이 뜨는지까지만 자동화 후보.
- `test_orders.py::test_payment_failed_order_also_expires` 전체 실행 중 1회 실패 관찰: 30초 주기 만료 배치가 테스트의 수동 만료 호출보다 먼저 처리하는 경합(4단계와 무관, 기존 문제). 재실행 4회·전체 1회 통과.
