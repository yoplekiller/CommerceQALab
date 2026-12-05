import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./specs",
  timeout: 30_000,
  retries: process.env.CI ? 1 : 0,
  workers: 1, // 모든 테스트가 같은 시드 DB를 공유하므로 병렬 실행하지 않는다
  reporter: [["list"], ["html", { open: "never" }], ["allure-playwright", { resultsDir: "../../allure-results" }]],
  use: {
    baseURL: process.env.WEB_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
