import { expect, test } from "@playwright/test";
import { ADMIN, loginUi, resetData, USER1 } from "./helpers";

test.beforeEach(async ({ request }) => {
  await resetData(request); // 데이터 초기화는 장애 설정도 모두 해제한다
});
test.afterEach(async ({ request }) => {
  await resetData(request); // 실패해도 장애가 남지 않게
});

test("QA-03 관리자가 상품 API에 500을 주입하면 화면에 오류가 보이고, 해제하면 복구된다", async ({ page }) => {
  await loginUi(page, ADMIN);
  await page.getByTestId("nav-admin").click();
  const row = page.locator('[data-testid="fault-row"][data-key="http.error"]');
  await row.getByTestId("param-status").fill("500");
  await row.getByTestId("fault-enable").click();
  await expect(row.getByTestId("fault-state")).toHaveText("켜짐");
  await expect(page.getByTestId("active-count")).toHaveText("활성 1개");

  await page.getByTestId("nav-products").click();
  await expect(page.getByTestId("products-error")).toHaveText("[장애 주입] HTTP 500");

  await page.getByTestId("nav-admin").click();
  await page.getByTestId("faults-reset").click();
  await expect(page.getByTestId("active-count")).toHaveText("활성 0개");
  await page.getByTestId("nav-products").click();
  await expect(page.getByTestId("product-total")).toHaveText("총 29개");
});

test("QA-06 잘못된 파라미터는 저장되지 않고 오류 메시지가 보인다", async ({ page }) => {
  await loginUi(page, ADMIN);
  await page.getByTestId("nav-admin").click();
  const row = page.locator('[data-testid="fault-row"][data-key="http.error"]');
  await row.getByTestId("param-status").fill("418");
  await row.getByTestId("fault-enable").click();
  await expect(page.getByTestId("notice")).toContainText("status는");
  await expect(row.getByTestId("fault-state")).toHaveText("꺼짐");
});

test("QA-07 정합성 검사 결과가 화면에 표시된다", async ({ page }) => {
  await loginUi(page, ADMIN);
  await page.getByTestId("nav-admin").click();
  await page.getByTestId("integrity-check").click();
  await expect(page.getByTestId("integrity-result")).toContainText("불일치 없음");
});

test("AUTH-05 일반 고객에게는 QA 관리자 메뉴가 보이지 않는다", async ({ page }) => {
  await loginUi(page, USER1);
  await expect(page.getByTestId("nav-admin")).toHaveCount(0);
});
