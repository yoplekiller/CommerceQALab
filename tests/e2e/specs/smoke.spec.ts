import { expect, test } from "@playwright/test";
import { loginUi, resetData, USER1 } from "./helpers";

// 시드 데이터를 공유하므로 순서대로 실행
test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ request }) => {
  await resetData(request);
});

test("AUTH-03 잘못된 비밀번호면 에러 메시지를 보여주고 로그인되지 않는다", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("email").fill(USER1.email);
  await page.getByTestId("password").fill("Wrong1234");
  await page.getByTestId("submit").click();
  await expect(page.getByTestId("login-error")).toHaveText("이메일 또는 비밀번호가 올바르지 않습니다");
  await expect(page.getByTestId("user-email")).toHaveCount(0);
});

test("PROD-02/03/04 검색·필터·정렬 결과가 화면에 반영된다", async ({ page }) => {
  await loginUi(page);
  await expect(page.getByTestId("product-total")).toHaveText("총 29개");

  await page.getByTestId("filter-category").selectOption("가전");
  await page.getByTestId("sort").selectOption("price_asc");
  await page.getByTestId("search-submit").click();
  await expect(page.getByTestId("product-total")).toHaveText("총 6개");
  await expect(page.getByTestId("product-name").first()).toHaveText("USB-C 충전기");

  await page.getByTestId("search-q").fill("존재하지않는상품");
  await page.getByTestId("search-submit").click();
  await expect(page.getByTestId("empty-result")).toBeVisible();
});

test("CART-02/04 상품을 담으면 장바구니 수량과 합계가 서버 계산값과 같다", async ({ page }) => {
  await loginUi(page);
  await page.getByTestId("search-q").fill("무선 이어폰");
  await page.getByTestId("search-submit").click();
  const card = page.getByTestId("product-card").filter({ hasText: "무선 이어폰" });
  await card.getByTestId("add-to-cart").click();
  await expect(page.getByTestId("notice")).toContainText("무선 이어폰");
  await card.getByTestId("add-to-cart").click();

  await page.getByTestId("nav-cart").click();
  await expect(page.getByTestId("cart-qty")).toHaveText("2");
  await expect(page.getByTestId("cart-total")).toHaveText("178,000원");

  await page.getByTestId("qty-dec").click();
  await expect(page.getByTestId("cart-total")).toHaveText("89,000원");

  await page.getByTestId("cart-remove").click();
  await expect(page.getByTestId("cart-empty")).toBeVisible();
});

test("CART-03 품절 상품은 담기 버튼이 비활성화된다", async ({ page }) => {
  await loginUi(page);
  await page.getByTestId("search-q").fill("품절 테스트");
  await page.getByTestId("search-submit").click();
  // 검색 응답이 오기 전 초기 목록(12개)을 잡지 않도록 결과 반영을 먼저 기다린다
  await expect(page.getByTestId("product-total")).toHaveText("총 1개");
  const button = page.getByTestId("product-card").filter({ hasText: "품절 테스트 상품" }).getByTestId("add-to-cart");
  await expect(button).toBeDisabled();
  await expect(button).toHaveText("품절");
});
