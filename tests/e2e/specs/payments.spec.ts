import { expect, test, type Page } from "@playwright/test";
import { loginUi, resetData } from "./helpers";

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
