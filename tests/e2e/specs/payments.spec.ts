import { expect, test, type Page } from "@playwright/test";
import { expireNow, loginUi, resetData } from "./helpers";

test.beforeEach(async ({ request }) => {
  await resetData(request);
});

async function orderEarphone(page: Page) {
  await loginUi(page);
  await page.getByTestId("search-q").fill("무선 이어폰");
  await page.getByTestId("search-submit").click();
  await expect(page.getByTestId("product-total")).toHaveText("총 1개");
  await page.getByTestId("add-to-cart").click();
  await expect(page.getByTestId("notice")).toContainText("무선 이어폰");
  await page.getByTestId("nav-cart").click();
  await page.getByTestId("place-order").click();
  await expect(page.getByTestId("order-status")).toHaveText("결제 대기");
}

test("PAY-01/PAY-04 결제하면 결제 완료가 되고, 환불하면 취소됨이 된다", async ({ page }) => {
  await orderEarphone(page);
  await page.getByTestId("order-pay").click();
  await expect(page.getByTestId("order-status")).toHaveText("결제 완료");
  await expect(page.getByTestId("order-pay")).toHaveCount(0);
  await expect(page.getByTestId("order-cancel")).toHaveCount(0);

  await page.getByTestId("order-refund").click();
  await expect(page.getByTestId("order-status")).toHaveText("취소됨");
  await expect(page.getByTestId("order-refund")).toHaveCount(0);
});

test("PAY-01 카드 거절이면 결제 실패가 되고, 정상 카드로 재결제할 수 있다", async ({ page }) => {
  await orderEarphone(page);
  await page.getByTestId("pg-scenario").selectOption("REJECT_CARD_PAYMENT");
  await page.getByTestId("order-pay").click();
  await expect(page.getByTestId("notice")).toHaveText("카드사에서 결제를 거절했습니다");
  await expect(page.getByTestId("order-status")).toHaveText("결제 실패");

  await page.getByTestId("pg-scenario").selectOption("SUCCESS");
  await page.getByTestId("order-pay").click();
  await expect(page.getByTestId("order-status")).toHaveText("결제 완료");
});

// ORD-05 화면: 결제창을 열기 전에 서버가 기한을 늘렸으면, 구매자가 결제창을 닫은 뒤 화면도 늘어난 기한을 보여야 한다.
// 토스 SDK는 가짜로 바꿔 "사용자 취소" 오류를 던지게 한다(키 없는 CI에서도 돌도록 설정 API도 가로챔).
// 12-08 브라우저 확인에서 발견: 서버 기한은 +15분인데 화면은 처음 5분 기한 그대로였음.
test("ORD-05 토스 결제창을 닫으면 화면의 결제 기한이 늘어난 기한으로 바뀐다", async ({ page }) => {
  await page.route("**/api/payments/config", (r) =>
    r.fulfill({ json: { default_provider: "mock", toss: { enabled: true, client_key: "test_ck_e2e_fake" } } }),
  );
  await page.route("https://js.tosspayments.com/**", (r) =>
    r.fulfill({
      contentType: "application/javascript",
      body:
        "window.TossPayments = Object.assign(() => ({ payment: () => ({ requestPayment: () =>" +
        " Promise.reject(Object.assign(new Error('사용자가 결제를 취소했습니다'), { code: 'USER_CANCEL' })) }) })," +
        " { ANONYMOUS: 'ANONYMOUS' });",
    }),
  );
  await orderEarphone(page);
  const before = (await page.getByTestId("order-expires").textContent()) ?? "";

  const windowCall = page.waitForResponse((r) => r.url().includes("/payment-window") && r.status() === 200);
  await page.getByTestId("order-pay-toss").click();
  const extended = await (await windowCall).json();
  await expect(page.getByTestId("notice")).toContainText("사용자가 결제를 취소했습니다");

  const expected = await page.evaluate((iso) => `결제 기한 ${new Date(iso).toLocaleTimeString("ko-KR")}`, extended.expires_at);
  expect(expected).not.toBe(before);
  await expect(page.getByTestId("order-expires")).toHaveText(expected);
});

test("ORD-05 기한이 지난 주문은 토스 결제창을 열지 않고 안내만 보인다", async ({ page, request }) => {
  await page.route("**/api/payments/config", (r) =>
    r.fulfill({ json: { default_provider: "mock", toss: { enabled: true, client_key: "test_ck_e2e_fake" } } }),
  );
  let sdkRequested = false;
  await page.route("https://js.tosspayments.com/**", (r) => {
    sdkRequested = true;
    return r.fulfill({ contentType: "application/javascript", body: "" });
  });
  await orderEarphone(page);
  const orderNo = (await page.getByTestId("order-no").first().textContent())?.trim() ?? "";
  expect(orderNo).toMatch(/^ORD-/);
  await expireNow(request, orderNo);

  const windowCall = page.waitForResponse((r) => r.url().includes("/payment-window"));
  await page.getByTestId("order-pay-toss").click();
  expect((await windowCall).status()).toBe(409);
  await expect(page.getByTestId("notice")).toHaveText("결제 기한이 지난 주문입니다");
  expect(sdkRequested).toBe(false);
});
