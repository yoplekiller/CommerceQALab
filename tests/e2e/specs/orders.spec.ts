import { expect, test, type Page } from "@playwright/test";
import { loginUi, resetData } from "./helpers";

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ request }) => {
  await resetData(request);
});

async function addToCart(page: Page, name: string) {
  await page.getByTestId("nav-products").click();
  await page.getByTestId("search-q").fill(name);
  await page.getByTestId("search-submit").click();
  await expect(page.getByTestId("product-total")).toHaveText("총 1개");
  await page.getByTestId("add-to-cart").click();
  await expect(page.getByTestId("notice")).toContainText(name);
}

test("CPN-01/ORD-01 쿠폰을 적용해 주문하면 주문내역에 할인된 결제금액과 결제 대기 상태가 보인다", async ({ page }) => {
  await loginUi(page);
  await addToCart(page, "무선 이어폰");
  await page.getByTestId("nav-cart").click();

  await page.getByTestId("coupon-code").fill("pct10");
  await page.getByTestId("coupon-apply").click();
  await expect(page.getByTestId("coupon-discount")).toContainText("-8,900원");
  await expect(page.getByTestId("pay-amount")).toHaveText("80,100원");

  await page.getByTestId("place-order").click();
  await expect(page.getByTestId("order-row")).toHaveCount(1);
  await expect(page.getByTestId("order-status")).toHaveText("결제 대기");
  await expect(page.getByTestId("order-total")).toHaveText("80,100원");

  await page.getByTestId("nav-cart").click();
  await expect(page.getByTestId("cart-empty")).toBeVisible();
});

test("CPN-02 최소 주문금액 미달 쿠폰은 에러를 보여주고 금액이 바뀌지 않는다", async ({ page }) => {
  await loginUi(page);
  await addToCart(page, "오버핏 후드티");
  await page.getByTestId("nav-cart").click();
  await page.getByTestId("coupon-code").fill("WELCOME5000");
  await page.getByTestId("coupon-apply").click();
  await expect(page.getByTestId("coupon-error")).toHaveText("50,000원 이상 주문 시 사용할 수 있습니다");
  await expect(page.getByTestId("pay-amount")).toHaveText("49,000원");
});

test("ORD-02 결제 대기 주문을 취소하면 상태가 취소됨으로 바뀌고 취소 버튼이 사라진다", async ({ page }) => {
  await loginUi(page);
  await page.getByTestId("nav-cart").click();
  await page.getByTestId("place-order").click(); // 이전 테스트에서 담은 후드티
  const row = page.getByTestId("order-row").filter({ hasText: "오버핏 후드티" });
  await expect(row.getByTestId("order-status")).toHaveText("결제 대기");

  await row.getByTestId("order-cancel").click();
  await expect(row.getByTestId("order-status")).toHaveText("취소됨");
  await expect(row.getByTestId("order-cancel")).toHaveCount(0);
});
