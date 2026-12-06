/**
 * 7단계: 장애 주입으로 재현한 화면을 DefectLens 입력 묶음으로 내보낸다 (exports/defectlens/<caseId>/).
 * 장애를 끈 화면(기대)과 켠 화면(실제)을 같은 크기로 찍어, DefectLens 비교 모드에 그대로 넣을 수 있게 한다.
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { loginUi, resetData } from "./helpers";
import { regionsOf, shot, writeEvidence } from "./defectlens";

const API = process.env.API_BASE_URL ?? "http://localhost:8000";
const QA = { "X-QA-Token": process.env.QA_TOKEN ?? "local-qa-token" };

test.use({ viewport: { width: 1280, height: 800 } });
test.beforeEach(async ({ request }) => resetData(request));
test.afterEach(async ({ request }) => resetData(request)); // 장애가 남지 않게

async function setFault(request: APIRequestContext, key: string, params: Record<string, unknown>) {
  const r = await request.put(`${API}/api/qa/faults/${key}`, { headers: QA, data: { enabled: true, params } });
  expect(r.ok(), await r.text()).toBeTruthy();
}

function expectBundle(dir: string) {
  const ticket = readFileSync(path.join(dir, "ticket.txt"), "utf8");
  for (const h of ["제목:", "재현 절차:", "기대 결과:", "실제 결과:"]) expect(ticket).toContain(h);
  const meta = JSON.parse(readFileSync(path.join(dir, "meta.json"), "utf8"));
  expect(meta.schema).toBe("commerce-qa-lab/defectlens-evidence@1");
  // 비교 모드는 같은 크기 이미지를 전제로 한다: PNG 헤더의 가로·세로가 같아야 한다
  const size = (f: string) => { const b = readFileSync(path.join(dir, f)); return [b.readUInt32BE(16), b.readUInt32BE(20)]; };
  expect(size("actual.png")).toEqual(size("expected.png"));
  expect(readFileSync(path.join(dir, "actual.png")).equals(readFileSync(path.join(dir, "expected.png")))).toBe(false);
}

async function searchEarphone(page: Page) {
  await page.getByTestId("search-q").fill("무선 이어폰");
  await page.getByTestId("search-submit").click();
  await expect(page.getByTestId("product-total")).toHaveText("총 1개");
}

test("QA-03 상품 API 500 장애 화면을 DefectLens 비교용으로 내보낸다", async ({ page, request }) => {
  await loginUi(page);
  await expect(page.getByTestId("product-total")).toHaveText("총 29개");
  const expectedPng = await shot(page);

  const params = { status: 500, path_prefix: "/api/products", method: "GET", probability: 1.0 };
  await setFault(request, "http.error", params);
  await page.reload();
  await expect(page.getByTestId("products-error")).toHaveText("[장애 주입] HTTP 500");
  const actualPng = await shot(page);

  const dir = writeEvidence({
    caseId: "http-500-products", page, expectedPng, actualPng, ignoreRegions: [],
    title: "[장애 재현] 상품 목록 API 500 응답 시 목록 대신 오류 문구만 표시됨",
    requirementIds: ["QA-03", "PROD-01"],
    fault: { key: "http.error", params },
    steps: ["user1@example.com 로 로그인한다", "상품 목록 화면을 연다 (총 29개 확인)",
            "장애 주입: GET /api/products 에 HTTP 500", "화면을 새로고침한다"],
    expected: "상품 목록이 표시된다 (장애 주입 전 화면 = expected.png)",
    actual: "목록 영역에 \"[장애 주입] HTTP 500\" 문구만 표시되고 상품이 보이지 않는다 (actual.png). 재시도 버튼·안내 문구 없음",
  });
  expectBundle(dir);
});

test("PAY-01 결제 후 주문 상태 미반영 장애 화면을 내보낸다 (주문번호는 무시 영역 후보)", async ({ page, request }) => {
  // 기대·실제 화면 모두 "새 데이터 + 주문 1건" 상태에서 찍는다 (화면 구성이 같아야 비교가 의미 있다)
  const orderAndPay = async () => {
    await page.goto("/");
    await page.evaluate(() => localStorage.clear());
    await loginUi(page);
    await searchEarphone(page);
    await page.getByTestId("add-to-cart").click();
    await expect(page.getByTestId("notice")).toContainText("무선 이어폰");
    await page.getByTestId("nav-cart").click();
    await page.getByTestId("place-order").click();
    await expect(page.getByTestId("order-status")).toHaveText("결제 대기");
    const confirmed = page.waitForResponse((r) => r.url().includes("/api/payments/confirm"));
    await page.getByTestId("order-pay").click();
    expect((await confirmed).status()).toBe(200); // 결제 자체는 성공
    await expect(page.getByTestId("order-pay").or(page.getByTestId("order-refund"))).toBeEnabled();
  };
  await orderAndPay();
  await expect(page.getByTestId("order-status")).toHaveText("결제 완료");
  const expectedPng = await shot(page);
  const ignore = await regionsOf(page.getByTestId("order-no"), "주문번호 (매번 다름) — expected.png");
  ignore.push(...await regionsOf(page.getByTestId("notice"), "안내 문구 속 주문번호 — expected.png"));

  await resetData(request);
  // 주문 반영 누락만 켜면 Mock PG 웹훅이 곧바로 고쳐 버린다 → 웹훅 누락까지 겹쳐야 불일치가 남는다 (5단계 API 테스트와 같은 조합)
  await setFault(request, "payment.skip_order_update", {});
  await setFault(request, "webhook.drop", {});
  await orderAndPay();
  // PG 승인·결제 저장은 됐지만 주문 상태가 안 바뀐 상태 (STATE_MISMATCH)
  await expect(page.getByTestId("order-status")).toHaveText("결제 대기");
  const actualPng = await shot(page);
  // 화면 안 모순: 안내는 "결제가 완료되었습니다", 배지는 "결제 대기" (스크린샷을 눈으로 보고 발견 → 단언으로 고정)
  await expect(page.getByTestId("notice")).toContainText("결제가 완료되었습니다");
  ignore.push(...await regionsOf(page.getByTestId("order-no"), "주문번호 (매번 다름) — actual.png"));
  ignore.push(...await regionsOf(page.getByTestId("notice"), "안내 문구 속 주문번호 — actual.png"));
  ignore.push(...await regionsOf(page.getByText(/결제 기한/), "결제 기한 시각 (매번 다름) — actual.png에만 있음"));

  const r = await request.get(`${API}/api/qa/integrity`, { headers: QA });
  expect((await r.json()).issues.map((i: { rule: string }) => i.rule)).toContain("STATE_MISMATCH");

  const dir = writeEvidence({
    caseId: "payment-state-mismatch", page, expectedPng, actualPng, ignoreRegions: ignore,
    title: "[장애 재현] 결제 승인 후에도 주문이 '결제 대기'로 남음 (주문·결제 상태 불일치)",
    requirementIds: ["PAY-01", "QA-05", "QA-07"],
    fault: { key: "payment.skip_order_update + webhook.drop", params: {} },
    steps: ["user1@example.com 로 로그인한다", "'무선 이어폰'을 장바구니에 담고 주문한다",
            "장애 주입: payment.skip_order_update (결제는 저장, 주문 상태는 안 바꿈) + webhook.drop (복구용 웹훅 누락)", "결제하기를 누른다 (Mock PG 승인 성공)"],
    expected: "주문 상태가 '결제 완료'로 바뀌고 결제 버튼이 사라진다 (expected.png)",
    actual: "주문 상태가 '결제 대기'로 남고 결제하기·주문 취소 버튼이 다시 보인다 (actual.png). 같은 화면 상단 안내는 '결제가 완료되었습니다'라고 표시해 서로 모순된다 → 고객이 다시 결제(이중 결제 시도)하거나 주문을 취소할 위험. 정합성 검사 STATE_MISMATCH (대사 실행 시 복구됨). 주문번호·결제 기한은 매번 달라 비교 시 무시 영역으로 지정",
  });
  expectBundle(dir);
});
