import { expect, test, type Page } from "@playwright/test";
import { loginUi, resetData } from "./helpers";

const XSS = `<img src=x onerror="window.__xss=1;alert(1)"><script>window.__xss=1</script><svg onload="window.__xss=1">`;

test.beforeEach(async ({ request }) => {
  await resetData(request);
});

/** 페이지에서 alert 등 대화상자가 뜨면 기록 (뜨면 XSS 실행된 것) */
function watchDialogs(page: Page) {
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  return dialogs;
}

async function expectNotExecuted(page: Page, dialogs: string[]) {
  expect(dialogs).toEqual([]);
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();
  await expect(page.locator('img[src="x"]')).toHaveCount(0);
}

test("SEC-02 검색어 XSS는 텍스트로만 다뤄진다 (반사형)", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await loginUi(page);
  await page.getByTestId("search-q").fill(XSS.slice(0, 100));
  await page.getByTestId("search-submit").click();
  await expect(page.getByTestId("product-total")).toHaveText("총 0개");
  await expectNotExecuted(page, dialogs);
});

test("SEC-02 환불 사유에 저장된 스크립트는 화면에 글자 그대로 보이고 실행되지 않는다 (저장형)", async ({ page, request }) => {
  const dialogs = watchDialogs(page);
  await loginUi(page);
  const token = await page.evaluate(() => localStorage.getItem("cqa_token"));
  const auth = { Authorization: `Bearer ${token}` };

  // 주문·결제·부분 환불(사유=XSS)은 API로 준비하고, 출력은 화면으로 확인
  const pid = (await (await request.get("/api/products", { params: { q: "무선 이어폰" } })).json()).items[0].id;
  expect((await request.post("/api/cart/items", { headers: auth, data: { product_id: pid, quantity: 1 } })).ok()).toBeTruthy();
  const order = await (await request.post("/api/orders", { headers: auth, data: {} })).json();
  const pg = await (await request.post("/api/mock-pg/checkout", { data: { order_no: order.order_no, amount: order.total_amount, scenario: "SUCCESS" } })).json();
  const paid = await request.post("/api/payments/confirm", {
    headers: { ...auth, "Idempotency-Key": crypto.randomUUID() },
    data: { payment_key: pg.payment_key, order_no: order.order_no, amount: order.total_amount },
  });
  expect(paid.ok()).toBeTruthy();
  const refund = await request.post(`/api/payments/${pg.payment_key}/cancel`, { headers: auth, data: { cancel_amount: 1000, reason: XSS } });
  expect(refund.ok()).toBeTruthy();

  await page.getByTestId("nav-orders").click();
  await page.getByTestId("order-detail-toggle").click();
  await expect(page.getByTestId("refund-reason")).toHaveText(XSS); // 태그가 해석되지 않고 문자 그대로
  await expectNotExecuted(page, dialogs);
});

test("AUTH-06 로그아웃하면 서버에서도 토큰이 폐기된다", async ({ page, request }) => {
  await loginUi(page);
  const token = await page.evaluate(() => localStorage.getItem("cqa_token"));
  const me = () => request.get("/api/auth/me", { headers: { Authorization: `Bearer ${token}` } });
  expect((await me()).status()).toBe(200);

  await page.getByTestId("logout").click();
  await expect(page.getByTestId("submit")).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("cqa_token"))).toBeNull();
  expect((await me()).status()).toBe(401); // 탈취된 토큰을 다시 써도 막힘
});

test("AUTH-06 로그인 5회 실패 후 잠금 안내가 보인다", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("email").fill("user2@example.com");
  const submit = async (pw: string) => {
    await page.getByTestId("password").fill(pw);
    const [res] = await Promise.all([
      page.waitForResponse((r) => r.url().endsWith("/api/auth/login")),
      page.getByTestId("submit").click(),
    ]);
    return res.status();
  };
  for (let i = 0; i < 5; i++) {
    expect(await submit("Wrong1234")).toBe(401);
    await expect(page.getByTestId("login-error")).toHaveText("이메일 또는 비밀번호가 올바르지 않습니다");
  }
  expect(await submit("User1234")).toBe(429); // 맞는 비밀번호도 잠금 중엔 거부
  await expect(page.getByTestId("login-error")).toContainText("로그인 시도가 너무 많습니다");
});
