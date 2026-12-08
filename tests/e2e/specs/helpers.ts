import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const USER1 = { email: "user1@example.com", password: "User1234" };
export const ADMIN = { email: "admin@example.com", password: "Admin1234" };
const API = process.env.API_BASE_URL ?? "http://localhost:8000";
const QA_TOKEN = process.env.QA_TOKEN ?? "local-qa-token";

export async function resetData(request: APIRequestContext) {
  const r = await request.post(`${API}/api/qa/reset`, { headers: { "X-QA-Token": QA_TOKEN } });
  expect(r.ok()).toBeTruthy();
}

export async function loginUi(page: Page, user = USER1) {
  await page.goto("/");
  await page.getByTestId("email").fill(user.email);
  await page.getByTestId("password").fill(user.password);
  await page.getByTestId("submit").click();
  await expect(page.getByTestId("user-email")).toHaveText(user.email);
}

// 결제 기한을 과거로 당긴다 (만료 배치는 돌리지 않음 → 상태는 결제 대기 그대로, 서버만 만료로 판단)
export async function expireNow(request: APIRequestContext, orderNo: string) {
  const r = await request.post(`${API}/api/qa/orders/${orderNo}/expire-now`, { headers: { "X-QA-Token": QA_TOKEN } });
  expect(r.ok()).toBeTruthy();
}
