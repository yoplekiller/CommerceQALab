# 요구사항 추적표 (자동 생성)

> `python integrations/autotc/traceability.py matrix` 로 다시 만든다. 손으로 고치지 말 것.
> API = pytest `req` 마커(수집 기준, parametrize는 1개로 셈), E2E = Playwright 제목 앞 ID. 테스트가 요구사항을 **충분히** 검증하는지는 이 표가 말해 주지 않는다 — 연결 여부만 보여 준다.

- 요구사항 51개 (구현·원칙 51개) · ID가 붙은 API 테스트 함수 188개
- **연결된 테스트가 없는 구현 요구사항: 2개** CART-05, SEC-07
- 문서에 없는 ID를 단 테스트: 없음

| ID | 요구사항 (앞부분) | 상태 | API | E2E |
|---|---|---|---:|---:|
| AUTH-01 | 이메일 + 비밀번호로 회원가입한다. 이메일은 중복될 수 없다(409). | ✅ | 3 | 0 |
| AUTH-02 | 비밀번호는 8~64자, 영문과 숫자를 각각 1자 이상 포함한다. bcrypt 해시로만 저장한다. | ✅ | 1 | 0 |
| AUTH-03 | 로그인하면 JWT access token(기본 60분)을 발급한다. 실패 사유는 구분하지 않고 401을 반환… | ✅ | 2 | 1 |
| AUTH-04 | 토큰이 없거나 만료·위조되면 보호 API는 401을 반환한다. | ✅ | 4 | 0 |
| AUTH-05 | 역할은 `customer` / `admin` 두 가지다. 관리자 API는 admin만 호출할 수 있다(403… | ✅ | 8 | 1 |
| AUTH-06 | 로그인 실패가 연속 5회이면 5분 잠금(429 `ACCOUNT_LOCKED`, 맞는 비밀번호도 거부). 없는… | ✅ 6단계 | 9 | 2 |
| PROD-01 | 상품 목록을 페이지 단위로 조회한다(`page` ≥ 1, `size` 1~100, 기본 20). | ✅ | 3 | 0 |
| PROD-02 | 키워드 검색: 상품명에 부분일치(대소문자 무시). | ✅ | 3 | 1 |
| PROD-03 | 필터: 카테고리, 최소·최대 가격, 재고 있는 상품만. `min_price > max_price`이면 422… | ✅ | 4 | 1 |
| PROD-04 | 정렬: `newest`(기본) / `price_asc` / `price_desc` / `name`. 그 외 … | ✅ | 3 | 1 |
| PROD-05 | 비활성 상품은 목록·상세에 노출하지 않는다(404). | ✅ | 3 | 0 |
| CART-01 | 로그인 사용자만 자기 장바구니를 조회·수정한다. 다른 사용자의 항목을 수정하면 404(IDOR 방지, 존재 … | ✅ | 2 | 0 |
| CART-02 | 같은 상품을 다시 담으면 수량을 합산한다. 한 상품 수량은 1~99다. | ✅ | 3 | 1 |
| CART-03 | 담는 수량이 현재 재고보다 크면 409 `OUT_OF_STOCK`를 반환한다. | ✅ | 3 | 1 |
| CART-04 | 금액(소계·합계)은 항상 서버가 현재 상품가로 계산한다. 클라이언트가 보낸 가격은 받지 않는다. | ✅ | 2 | 1 |
| CART-05 ⚠️ | 쿠폰 적용 → 2.4a 쿠폰(CPN) 참고 | ✅ 2단계 | 0 | 0 |
| ORD-01 | 장바구니로 주문을 생성하면 `PENDING_PAYMENT` 상태로 시작하고 재고를 **예약**하며 장바구니를… | ✅ 2단계 | 4 | 1 |
| ORD-02 | 주문 상태는 [04_STATE_MACHINE.md](04_STATE_MACHINE.md)에 정의된 전이만 허… | ✅ 2단계 | 6 | 1 |
| ORD-03 | 결제가 **5분**(`ORDER_PAYMENT_TTL_SECONDS`, 테스트 환경 기준으로 결정) 안에 되… | ✅ 2단계 | 6 | 0 |
| ORD-04 | 내 주문 목록(최신순)·상세(상태 이력 포함)를 조회한다. 남의 주문은 404. | ✅ 2단계 | 2 | 0 |
| ORD-05 | 외부 결제창(토스)을 열기 직전 결제 기한을 **지금+15분**으로 늘린다(주문 생성+20분 상한, 줄이지 … | ✅ 4단계 후속 | 6 | 0 |
| STK-01 | 재고는 음수가 될 수 없다. 동시 주문에서도 초과 판매(overselling)가 없어야 한다(행 잠금 + S… | ✅ 2단계 | 7 | 0 |
| STK-02 | 모든 재고 변동은 `stock_movements` 원장에 남긴다(INITIAL·RESERVE·RELEASE·… | ✅ 2단계 | 4 | 0 |
| CPN-01 | 정액(FIXED)·정률(PERCENT, 원 단위 절사, 상한 있음) 할인. 할인액은 상품 금액을 넘지 않는다… | ✅ | 3 | 1 |
| CPN-02 | 최소 주문금액(이상이면 사용 가능)·만료일·비활성 검사. | ✅ | 2 | 1 |
| CPN-03 | **주문 1건에 쿠폰 1장** — 중복 적용 불가 (사용자 결정 2026-12-05). | ✅ | 1 | 0 |
| CPN-04 | 같은 쿠폰은 사용자당 1회. 선착순 수량(usage_limit)은 동시 요청에서도 초과되지 않는다. | ✅ | 3 | 0 |
| CPN-05 | 결제 전 취소·만료 시 쿠폰을 돌려준다. 결제 후 취소 시에는 돌려주지 않는다. | ✅ | 3 | 0 |
| PAY-01 | PG는 어댑터 인터페이스로 추상화한다: `MockPG`(자체)와 `TossPG`(Sandbox)를 `PG_P… | ✅ 3단계(Mock) / ✅ 4단계(Toss Sandbox) | 11 | 3 |
| PAY-02 | 결제 승인 시 서버에 저장된 주문 금액과 요청 금액이 다르면 **PG를 호출하기 전에** 거부한다(금액 변조… | ✅ 3단계 | 2 | 0 |
| PAY-03 | 같은 주문에 대한 승인 요청이 중복으로 들어와도 결제는 1건만 생성한다. `Idempotency-Key` 필… | ✅ 3단계 | 7 | 0 |
| PAY-04 | 전체 취소와 부분 취소(금액 기준)를 지원한다. 누적 취소 금액은 결제 금액을 넘을 수 없다(동시 요청 포함… | ✅ 3단계 | 10 | 1 |
| PAY-07 | PG 승인 후 DB 반영이 실패하면 PG에 즉시 승인 취소(망취소)를 요청한다. 망취소도 못 했으면 웹훅·대… | ✅ 5단계 검증 | 1 | 0 |
| PAY-05 | 웹훅을 수신해 결제 상태를 동기화한다. 서명을 검증하고, 같은 이벤트가 중복으로 와도 한 번만 반영하며, 본… | ✅ 5단계(Mock PG) / 🟡 4단계(Toss: 서명·중복·재조회 구현, 실제 토스 웹훅은 개인 개발자 키라 미수신 — 상점 계약 필요) | 15 | 0 |
| PAY-06 | 카드번호 등 결제수단 원본은 저장하지 않는다. PG 키는 환경변수로만 받는다. | 원칙(전 단계) | 1 | 0 |
| SHIP-01 | 관리자가 `PAID → PREPARING → SHIPPED → DELIVERED` 순서로 상태를 바꾼다. 관… | ✅ 2단계 | 3 | 0 |
| QA-01 | 테스트 데이터 초기화: 모든 데이터를 지우고 기본 시드(관리자 1, 고객 2, 상품 30)를 넣는다. | ✅ | 2 | 0 |
| QA-02 | QA API는 `APP_ENV`가 `production`이면 비활성(404), 아니면 `X-QA-Token`… | ✅ | 3 | 0 |
| QA-03 | 장애 주입: HTTP 400/401/403/404/500, 지연·타임아웃 (경로·메서드·확률 지정, 응답에 … | ✅ 5단계 | 6 | 2 |
| QA-04 | 장애 주입: 결제 승인 실패, 중복 결제(취약 모드), 결제 성공 후 주문 반영 실패(망취소 있음/없음) | ✅ 5단계 | 4 | 0 |
| QA-05 | 장애 주입: 웹훅 중복·누락·지연, 재고 동시성 충돌(취약 모드), 주문·결제 상태 불일치 | ✅ 5단계 | 6 | 0 |
| QA-06 | 모든 장애 모드는 **기본 비활성**이고, 한 번에 전부 초기화할 수 있다(데이터 초기화 시에도 해제). 장… | ✅ 5단계 | 7 | 1 |
| QA-07 | 정합성 검사 API: 주문·결제·재고 사이의 불일치 목록을 반환한다. | ✅ 3단계 (INT-01~06 + 상태 매핑 STATE_MISMATCH) | 1 | 1 |
| QA-08 | 데이터 셋업 API(외부 QA 도구 연동용, `X-QA-Token`): 회원·1회용 쿠폰 생성, 상품 재고 … | ✅ 7단계 | 13 | 0 |
| SEC-01 | SQL Injection: 모든 쿼리는 ORM 바인딩만 쓰고, 정렬 컬럼은 화이트리스트로만 받는다. 페이로드… | ✅ 1단계 / 6단계 확장 | 10 | 0 |
| SEC-02 | XSS: API는 입력을 HTML로 렌더링하지 않고, 프론트는 React 기본 escape만 사용한다(`da… | ✅ 6단계 | 6 | 2 |
| SEC-03 | IDOR: 다른 사용자의 장바구니·주문·결제에 접근하면 404 (없는 리소스와 같은 응답). OpenAPI의… | ✅ 6단계 (전 리소스 + 자동 매트릭스) | 9 | 0 |
| SEC-04 | 결제 금액 변조 방어 (PAY-02) | ✅ 3단계 | 3 | 0 |
| SEC-05 | 인증·세션: 만료·위조 토큰 거부, 비밀번호 해시 저장, 응답에 해시 비노출. 토큰의 role은 믿지 않고 … | ✅ 1단계 / 6단계 확장 | 4 | 0 |
| SEC-06 | 의도적 취약 모드는 QA 관리자 토글로만 켜고 기본값은 꺼짐, `APP_ENV=production`이면 동작… | ✅ 5·6단계 | 7 | 0 |
| SEC-07 ⚠️ | CI 보안 스캔: Bandit(SAST), pip-audit·npm audit(의존성 CVE), ZAP ba… | ✅ 6단계 | 0 | 0 |

## 요구사항별 테스트 목록

<details><summary>AUTH-01 (3)</summary>

- `tests/api/test_auth.py::test_register_then_login`
- `tests/api/test_auth.py::test_register_duplicate_email_case_insensitive`
- `tests/api/test_auth.py::test_register_invalid_email`

</details>
<details><summary>AUTH-02 (1)</summary>

- `tests/api/test_auth.py::test_password_rule_boundaries`

</details>
<details><summary>AUTH-03 (3)</summary>

- `tests/api/test_auth.py::test_login_failure_does_not_reveal_account_existence`
- `tests/api/test_session.py::test_lockout_does_not_reveal_account_existence`
- `smoke.spec.ts › AUTH-03 잘못된 비밀번호면 에러 메시지를 보여주고 로그인되지 않는다`

</details>
<details><summary>AUTH-04 (4)</summary>

- `tests/api/test_access_control.py::test_every_protected_endpoint_rejects_anonymous`
- `tests/api/test_auth.py::test_me_requires_token`
- `tests/api/test_auth.py::test_tampered_and_alg_none_tokens_rejected`
- `tests/api/test_auth.py::test_clock_skew_tolerance_and_limit`

</details>
<details><summary>AUTH-05 (9)</summary>

- `tests/api/test_access_control.py::test_every_admin_endpoint_forbidden_for_customer`
- `tests/api/test_auth.py::test_admin_api_forbidden_for_customer`
- `tests/api/test_auth.py::test_admin_api_allowed_for_admin`
- `tests/api/test_faults_http.py::test_fault_admin_requires_admin`
- `tests/api/test_order_state.py::test_customer_cannot_use_admin_order_api`
- `tests/api/test_refunds.py::test_admin_can_cancel_any_payment`
- `tests/api/test_session.py::test_role_in_token_is_not_trusted`
- `tests/api/test_stock_concurrency.py::test_customer_cannot_adjust_stock`
- `admin-faults.spec.ts › AUTH-05 일반 고객에게는 QA 관리자 메뉴가 보이지 않는다`

</details>
<details><summary>AUTH-06 (11)</summary>

- `tests/api/test_session.py::test_lockout_after_consecutive_failures`
- `tests/api/test_session.py::test_success_resets_failure_count`
- `tests/api/test_session.py::test_lock_expires`
- `tests/api/test_session.py::test_lockout_does_not_reveal_account_existence`
- `tests/api/test_session.py::test_concurrent_bruteforce_still_limited`
- `tests/api/test_session.py::test_logout_invalidates_all_tokens`
- `tests/api/test_session.py::test_token_without_version_rejected`
- `tests/api/test_session.py::test_lockout_cannot_be_bypassed_by_email_case`
- `tests/api/test_vuln_modes.py::test_no_login_lockout_mode`
- `security.spec.ts › AUTH-06 로그아웃하면 서버에서도 토큰이 폐기된다`
- `security.spec.ts › AUTH-06 로그인 5회 실패 후 잠금 안내가 보인다`

</details>
<details><summary>PROD-01 (3)</summary>

- `tests/api/test_products.py::test_default_paging`
- `tests/api/test_products.py::test_last_page_and_beyond`
- `tests/api/test_products.py::test_invalid_paging_rejected`

</details>
<details><summary>PROD-02 (4)</summary>

- `tests/api/test_products.py::test_search_partial_and_case_insensitive`
- `tests/api/test_products.py::test_search_percent_is_literal`
- `tests/api/test_products.py::test_search_no_result`
- `smoke.spec.ts › PROD-02/03/04 검색·필터·정렬 결과가 화면에 반영된다`

</details>
<details><summary>PROD-03 (5)</summary>

- `tests/api/test_products.py::test_filter_category_and_price_range`
- `tests/api/test_products.py::test_price_boundary_is_inclusive`
- `tests/api/test_products.py::test_min_greater_than_max_rejected`
- `tests/api/test_products.py::test_in_stock_filter_excludes_sold_out`
- `smoke.spec.ts › PROD-02/03/04 검색·필터·정렬 결과가 화면에 반영된다`

</details>
<details><summary>PROD-04 (4)</summary>

- `tests/api/test_products.py::test_sort_order`
- `tests/api/test_products.py::test_sort_newest_is_default`
- `tests/api/test_products.py::test_sort_rejects_unknown_value`
- `smoke.spec.ts › PROD-02/03/04 검색·필터·정렬 결과가 화면에 반영된다`

</details>
<details><summary>PROD-05 (3)</summary>

- `tests/api/test_cart.py::test_unknown_product_cannot_be_added`
- `tests/api/test_products.py::test_inactive_product_hidden`
- `tests/api/test_products.py::test_product_detail_and_404`

</details>
<details><summary>CART-01 (2)</summary>

- `tests/api/test_cart.py::test_cart_requires_login`
- `tests/api/test_cart.py::test_idor_other_users_cart_item_is_not_found`

</details>
<details><summary>CART-02 (4)</summary>

- `tests/api/test_cart.py::test_add_same_product_merges_quantity_and_server_calculates_total`
- `tests/api/test_cart.py::test_add_quantity_out_of_range`
- `tests/api/test_cart.py::test_merged_quantity_over_limit`
- `smoke.spec.ts › CART-02/04 상품을 담으면 장바구니 수량과 합계가 서버 계산값과 같다`

</details>
<details><summary>CART-03 (4)</summary>

- `tests/api/test_cart.py::test_stock_boundary`
- `tests/api/test_cart.py::test_sold_out_product_cannot_be_added`
- `tests/api/test_cart.py::test_update_quantity_and_stock_check`
- `smoke.spec.ts › CART-03 품절 상품은 담기 버튼이 비활성화된다`

</details>
<details><summary>CART-04 (3)</summary>

- `tests/api/test_cart.py::test_add_same_product_merges_quantity_and_server_calculates_total`
- `tests/api/test_cart.py::test_client_price_is_ignored`
- `smoke.spec.ts › CART-02/04 상품을 담으면 장바구니 수량과 합계가 서버 계산값과 같다`

</details>
<details><summary>ORD-01 (5)</summary>

- `tests/api/test_coupons.py::test_order_applies_coupon_and_it_cannot_be_reused`
- `tests/api/test_orders.py::test_create_order_reserves_stock_and_clears_cart`
- `tests/api/test_orders.py::test_empty_cart_cannot_be_ordered`
- `tests/api/test_stock_concurrency.py::test_double_submit_creates_single_order`
- `orders.spec.ts › CPN-01/ORD-01 쿠폰을 적용해 주문하면 주문내역에 할인된 결제금액과 결제 대기 상태가 보인다`

</details>
<details><summary>ORD-02 (7)</summary>

- `tests/api/test_order_state.py::test_transition_table`
- `tests/api/test_order_state.py::test_cancel_after_payment_releases_stock`
- `tests/api/test_orders.py::test_user_cancel_restores_stock_and_records_history`
- `tests/api/test_orders.py::test_user_cannot_cancel_after_payment`
- `tests/api/test_payments.py::test_declined_payment_then_retry_succeeds`
- `tests/api/test_refunds.py::test_cannot_cancel_after_preparing`
- `orders.spec.ts › ORD-02 결제 대기 주문을 취소하면 상태가 취소됨으로 바뀌고 취소 버튼이 사라진다`

</details>
<details><summary>ORD-03 (6)</summary>

- `tests/api/test_orders.py::test_payment_deadline_is_five_minutes`
- `tests/api/test_orders.py::test_expired_order_is_cancelled_by_job_and_stock_restored`
- `tests/api/test_orders.py::test_payment_failed_order_also_expires`
- `tests/api/test_payments.py::test_expired_or_cancelled_order_cannot_be_paid`
- `tests/api/test_payments.py::test_payment_vs_expiry_race`
- `tests/api/test_stock_concurrency.py::test_cancel_and_expiry_race_releases_stock_once`

</details>
<details><summary>ORD-04 (2)</summary>

- `tests/api/test_orders.py::test_idor_other_users_order_is_not_found`
- `tests/api/test_orders.py::test_my_orders_newest_first`

</details>
<details><summary>ORD-05 (6)</summary>

- `tests/api/test_payment_window.py::test_extends_deadline_to_15_minutes`
- `tests/api/test_payment_window.py::test_repeated_calls_never_exceed_cap`
- `tests/api/test_payment_window.py::test_extended_order_survives_expiry_job`
- `tests/api/test_payment_window.py::test_expired_order_is_not_revived`
- `tests/api/test_payment_window.py::test_paid_order_rejected`
- `tests/api/test_payment_window.py::test_other_users_order_is_404`

</details>
<details><summary>STK-01 (7)</summary>

- `tests/api/test_faults_domain.py::test_unsafe_reservation_reproduces_overselling`
- `tests/api/test_faults_domain.py::test_after_disabling_unsafe_mode_no_overselling`
- `tests/api/test_orders.py::test_stock_reduced_after_cart_blocks_order`
- `tests/api/test_stock_concurrency.py::test_no_overselling_under_concurrent_orders`
- `tests/api/test_stock_concurrency.py::test_double_submit_creates_single_order`
- `tests/api/test_stock_concurrency.py::test_cancel_and_expiry_race_releases_stock_once`
- `tests/api/test_stock_concurrency.py::test_stock_cannot_go_negative`

</details>
<details><summary>STK-02 (4)</summary>

- `tests/api/test_order_state.py::test_cancel_after_payment_releases_stock`
- `tests/api/test_orders.py::test_create_order_reserves_stock_and_clears_cart`
- `tests/api/test_refunds.py::test_full_cancel_refunds_and_restores_stock`
- `tests/api/test_stock_concurrency.py::test_admin_stock_adjust_and_ledger`

</details>
<details><summary>CPN-01 (4)</summary>

- `tests/api/test_coupons.py::test_fixed_coupon_discount`
- `tests/api/test_coupons.py::test_coupon_code_is_case_insensitive`
- `tests/api/test_coupons.py::test_percent_coupon_with_cap`
- `orders.spec.ts › CPN-01/ORD-01 쿠폰을 적용해 주문하면 주문내역에 할인된 결제금액과 결제 대기 상태가 보인다`

</details>
<details><summary>CPN-02 (3)</summary>

- `tests/api/test_coupons.py::test_min_order_amount_boundary`
- `tests/api/test_coupons.py::test_expired_and_unknown_coupon`
- `orders.spec.ts › CPN-02 최소 주문금액 미달 쿠폰은 에러를 보여주고 금액이 바뀌지 않는다`

</details>
<details><summary>CPN-03 (1)</summary>

- `tests/api/test_coupons.py::test_only_one_coupon_per_order`

</details>
<details><summary>CPN-04 (3)</summary>

- `tests/api/test_coupons.py::test_order_applies_coupon_and_it_cannot_be_reused`
- `tests/api/test_coupons.py::test_limited_coupon_exhausted`
- `tests/api/test_coupons.py::test_limited_coupon_concurrent_use_only_one_wins`

</details>
<details><summary>CPN-05 (3)</summary>

- `tests/api/test_coupons.py::test_coupon_restored_when_cancelled_before_payment`
- `tests/api/test_coupons.py::test_coupon_not_restored_when_cancelled_after_payment`
- `tests/api/test_refunds.py::test_refund_does_not_restore_coupon`

</details>
<details><summary>PAY-01 (14)</summary>

- `tests/api/test_faults_domain.py::test_forced_decline_overrides_success_card`
- `tests/api/test_payments.py::test_payment_success_marks_order_paid`
- `tests/api/test_payments.py::test_declined_payment_then_retry_succeeds`
- `tests/api/test_payments.py::test_expired_or_cancelled_order_cannot_be_paid`
- `tests/api/test_payments.py::test_already_paid_order`
- `tests/api/test_payments.py::test_payment_key_of_other_order_rejected_by_pg`
- `tests/api/test_payments.py::test_payment_vs_expiry_race`
- `tests/api/test_toss_sandbox.py::test_config_gives_public_client_key_only`
- `tests/api/test_toss_sandbox.py::test_unknown_toss_payment_key_is_rejected_by_real_toss`
- `tests/api/test_toss_sandbox.py::test_mock_payments_still_work_when_toss_enabled`
- `tests/api/test_toss_sandbox.py::test_without_toss_keys_order_checks_run_first_then_pg_error`
- `defectlens-export.spec.ts › PAY-01 결제 후 주문 상태 미반영 장애 화면을 내보낸다 (주문번호는 무시 영역 후보)`
- `payments.spec.ts › PAY-01/PAY-04 결제하면 결제 완료가 되고, 환불하면 취소됨이 된다`
- `payments.spec.ts › PAY-01 카드 거절이면 결제 실패가 되고, 정상 카드로 재결제할 수 있다`

</details>
<details><summary>PAY-02 (2)</summary>

- `tests/api/test_payments.py::test_amount_tampering_rejected_before_pg`
- `tests/api/test_toss_sandbox.py::test_tampered_amount_is_blocked_before_calling_toss`

</details>
<details><summary>PAY-03 (7)</summary>

- `tests/api/test_faults_domain.py::test_duplicate_guard_off_allows_double_charge_and_integrity_catches_it`
- `tests/api/test_payments.py::test_idempotency_key_required`
- `tests/api/test_payments.py::test_same_idempotency_key_replays_response`
- `tests/api/test_payments.py::test_declined_result_is_also_replayed`
- `tests/api/test_payments.py::test_same_key_with_different_body_rejected`
- `tests/api/test_payments.py::test_concurrent_confirm_same_key_single_payment`
- `tests/api/test_payments.py::test_concurrent_confirm_different_keys_single_payment`

</details>
<details><summary>PAY-04 (11)</summary>

- `tests/api/test_refunds.py::test_full_cancel_refunds_and_restores_stock`
- `tests/api/test_refunds.py::test_partial_cancels_then_rest`
- `tests/api/test_refunds.py::test_partial_cancel_boundary_exact_balance`
- `tests/api/test_refunds.py::test_cancel_amount_must_be_positive`
- `tests/api/test_refunds.py::test_cancel_after_fully_cancelled`
- `tests/api/test_refunds.py::test_cannot_cancel_after_preparing`
- `tests/api/test_refunds.py::test_concurrent_partial_cancels_cannot_exceed_balance`
- `tests/api/test_refunds.py::test_refund_does_not_restore_coupon`
- `tests/api/test_refunds.py::test_admin_can_cancel_any_payment`
- `tests/api/test_toss_sandbox.py::test_without_toss_keys_unknown_payment_cancel_is_404`
- `payments.spec.ts › PAY-01/PAY-04 결제하면 결제 완료가 되고, 환불하면 취소됨이 된다`

</details>
<details><summary>PAY-07 (1)</summary>

- `tests/api/test_faults_domain.py::test_db_failure_after_approval_is_compensated`

</details>
<details><summary>PAY-05 (15)</summary>

- `tests/api/test_faults_domain.py::test_db_failure_without_compensation_recovered_by_webhook`
- `tests/api/test_faults_domain.py::test_dropped_webhook_recovered_by_reconcile`
- `tests/api/test_faults_domain.py::test_orphan_approval_on_expired_order_is_refunded`
- `tests/api/test_faults_domain.py::test_duplicate_webhooks_processed_once`
- `tests/api/test_faults_domain.py::test_delayed_webhook_eventually_fixes_mismatch`
- `tests/api/test_faults_domain.py::test_forged_webhook_rejected`
- `tests/api/test_faults_domain.py::test_refund_webhook_is_consistent`
- `tests/api/test_toss_sandbox.py::test_webhook_body_is_not_trusted_unknown_payment_ignored`
- `tests/api/test_toss_sandbox.py::test_webhook_same_body_twice_is_processed_once`
- `tests/api/test_toss_sandbox.py::test_webhook_without_signature_rejected`
- `tests/api/test_toss_sandbox.py::test_webhook_forged_signature_rejected`
- `tests/api/test_toss_sandbox.py::test_webhook_tampered_body_rejected`
- `tests/api/test_toss_sandbox.py::test_webhook_stale_transmission_time_rejected`
- `tests/api/test_toss_sandbox.py::test_reconcile_covers_toss_without_breaking`
- `tests/api/test_toss_sandbox.py::test_without_security_key_webhook_is_refused`

</details>
<details><summary>PAY-06 (1)</summary>

- `tests/api/test_payments.py::test_payment_response_has_no_card_data`

</details>
<details><summary>SHIP-01 (3)</summary>

- `tests/api/test_order_state.py::test_admin_shipping_flow`
- `tests/api/test_order_state.py::test_admin_cannot_skip_shipping_steps`
- `tests/api/test_order_state.py::test_admin_cannot_set_payment_states`

</details>
<details><summary>QA-01 (2)</summary>

- `tests/api/test_health_qa.py::test_qa_reset_restores_seed`
- `tests/api/test_health_qa.py::test_concurrent_resets_are_serialized`

</details>
<details><summary>QA-02 (3)</summary>

- `tests/api/test_access_control.py::test_every_protected_endpoint_rejects_anonymous`
- `tests/api/test_access_control.py::test_qa_endpoints_reject_customer_and_admin_jwt`
- `tests/api/test_health_qa.py::test_qa_api_requires_token`

</details>
<details><summary>QA-03 (8)</summary>

- `tests/api/test_faults_http.py::test_http_error_injection`
- `tests/api/test_faults_http.py::test_http_error_method_filter`
- `tests/api/test_faults_http.py::test_probability_zero_never_fires`
- `tests/api/test_faults_http.py::test_latency_injection`
- `tests/api/test_faults_http.py::test_timeout_injection_client_times_out`
- `tests/api/test_faults_http.py::test_timeout_returns_504_if_client_waits`
- `admin-faults.spec.ts › QA-03 관리자가 상품 API에 500을 주입하면 화면에 오류가 보이고, 해제하면 복구된다`
- `defectlens-export.spec.ts › QA-03 상품 API 500 장애 화면을 DefectLens 비교용으로 내보낸다`

</details>
<details><summary>QA-04 (4)</summary>

- `tests/api/test_faults_domain.py::test_forced_decline_overrides_success_card`
- `tests/api/test_faults_domain.py::test_db_failure_after_approval_is_compensated`
- `tests/api/test_faults_domain.py::test_db_failure_without_compensation_recovered_by_webhook`
- `tests/api/test_faults_domain.py::test_duplicate_guard_off_allows_double_charge_and_integrity_catches_it`

</details>
<details><summary>QA-05 (6)</summary>

- `tests/api/test_faults_domain.py::test_dropped_webhook_recovered_by_reconcile`
- `tests/api/test_faults_domain.py::test_orphan_approval_on_expired_order_is_refunded`
- `tests/api/test_faults_domain.py::test_state_mismatch_detected_and_fixed`
- `tests/api/test_faults_domain.py::test_duplicate_webhooks_processed_once`
- `tests/api/test_faults_domain.py::test_delayed_webhook_eventually_fixes_mismatch`
- `tests/api/test_faults_domain.py::test_unsafe_reservation_reproduces_overselling`

</details>
<details><summary>QA-06 (8)</summary>

- `tests/api/test_faults_domain.py::test_after_disabling_unsafe_mode_no_overselling`
- `tests/api/test_faults_http.py::test_all_faults_disabled_by_default`
- `tests/api/test_faults_http.py::test_reset_disables_everything`
- `tests/api/test_faults_http.py::test_data_reset_also_clears_faults`
- `tests/api/test_faults_http.py::test_disable_single_fault`
- `tests/api/test_faults_http.py::test_invalid_fault_params_rejected`
- `tests/api/test_vuln_modes.py::test_vuln_modes_off_by_default_and_after_reset`
- `admin-faults.spec.ts › QA-06 잘못된 파라미터는 저장되지 않고 오류 메시지가 보인다`

</details>
<details><summary>QA-07 (2)</summary>

- `tests/api/test_refunds.py::test_integrity_detects_state_mismatch`
- `admin-faults.spec.ts › QA-07 정합성 검사 결과가 화면에 표시된다`

</details>
<details><summary>QA-08 (13)</summary>

- `tests/api/test_qa_setup.py::test_create_user_accepts_test_domain_and_rejects_duplicate`
- `tests/api/test_qa_setup.py::test_order_goes_through_real_flow_and_is_paid`
- `tests/api/test_qa_setup.py::test_order_without_payment_stays_pending`
- `tests/api/test_qa_setup.py::test_duplicate_lines_are_summed_like_cart`
- `tests/api/test_qa_setup.py::test_issued_coupon_applies_rules_and_is_single_use`
- `tests/api/test_qa_setup.py::test_coupon_validation`
- `tests/api/test_qa_setup.py::test_stock_rules_still_apply`
- `tests/api/test_qa_setup.py::test_declined_payment_is_returned_not_hidden`
- `tests/api/test_qa_setup.py::test_fault_injection_applies_to_setup_orders`
- `tests/api/test_qa_setup.py::test_status_progress_then_refund_rules`
- `tests/api/test_qa_setup.py::test_refund_goes_through_payment_cancel`
- `tests/api/test_qa_setup.py::test_why_refund_endpoint_exists`
- `tests/api/test_qa_setup.py::test_set_stock_writes_ledger`

</details>
<details><summary>SEC-01 (10)</summary>

- `tests/api/test_products.py::test_sort_rejects_unknown_value`
- `tests/api/test_security_basics.py::test_sqli_in_search_is_treated_as_text`
- `tests/api/test_security_basics.py::test_sqli_in_login`
- `tests/api/test_security_basics.py::test_sqli_in_category_filter`
- `tests/api/test_security_injection.py::test_sqli_search_no_match_no_delay`
- `tests/api/test_security_injection.py::test_sqli_category_and_sort`
- `tests/api/test_security_injection.py::test_sqli_coupon_code`
- `tests/api/test_security_injection.py::test_sqli_path_params`
- `tests/api/test_security_injection.py::test_sqli_register_password_is_just_text`
- `tests/api/test_vuln_modes.py::test_sqli_search_mode`

</details>
<details><summary>SEC-02 (8)</summary>

- `tests/api/test_security_basics.py::test_xss_payload_returned_only_as_json`
- `tests/api/test_security_headers.py::test_web_security_headers`
- `tests/api/test_security_headers.py::test_api_through_web_has_single_nosniff`
- `tests/api/test_security_headers.py::test_frontend_has_no_raw_html_sinks`
- `tests/api/test_security_injection.py::test_xss_reflected_inputs_are_json_only`
- `tests/api/test_security_injection.py::test_xss_stored_in_cancel_reason_returned_verbatim_as_data`
- `security.spec.ts › SEC-02 검색어 XSS는 텍스트로만 다뤄진다 (반사형)`
- `security.spec.ts › SEC-02 환불 사유에 저장된 스크립트는 화면에 글자 그대로 보이고 실행되지 않는다 (저장형)`

</details>
<details><summary>SEC-03 (9)</summary>

- `tests/api/test_access_control.py::test_idor_orders_payments_cart`
- `tests/api/test_access_control.py::test_idor_response_same_as_nonexistent`
- `tests/api/test_cart.py::test_idor_other_users_cart_item_is_not_found`
- `tests/api/test_orders.py::test_idor_other_users_order_is_not_found`
- `tests/api/test_payments.py::test_cannot_pay_other_users_order`
- `tests/api/test_refunds.py::test_other_user_cannot_cancel_payment`
- `tests/api/test_security_injection.py::test_sqli_path_params`
- `tests/api/test_toss_sandbox.py::test_without_toss_keys_unknown_payment_cancel_is_404`
- `tests/api/test_vuln_modes.py::test_idor_orders_mode`

</details>
<details><summary>SEC-04 (3)</summary>

- `tests/api/test_cart.py::test_client_price_is_ignored`
- `tests/api/test_faults_domain.py::test_forged_webhook_rejected`
- `tests/api/test_payments.py::test_amount_tampering_rejected_before_pg`

</details>
<details><summary>SEC-05 (4)</summary>

- `tests/api/test_auth.py::test_clock_skew_tolerance_and_limit`
- `tests/api/test_payments.py::test_payment_response_has_no_card_data`
- `tests/api/test_security_basics.py::test_error_does_not_leak_internals`
- `tests/api/test_session.py::test_role_in_token_is_not_trusted`

</details>
<details><summary>SEC-06 (7)</summary>

- `tests/api/test_faults_domain.py::test_duplicate_guard_off_allows_double_charge_and_integrity_catches_it`
- `tests/api/test_faults_domain.py::test_unsafe_reservation_reproduces_overselling`
- `tests/api/test_faults_http.py::test_fault_admin_requires_admin`
- `tests/api/test_vuln_modes.py::test_sqli_search_mode`
- `tests/api/test_vuln_modes.py::test_idor_orders_mode`
- `tests/api/test_vuln_modes.py::test_no_login_lockout_mode`
- `tests/api/test_vuln_modes.py::test_vuln_modes_off_by_default_and_after_reset`

</details>
