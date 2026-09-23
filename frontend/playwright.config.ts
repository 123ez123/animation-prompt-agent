import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  // Prefer the installed Chrome when the managed Playwright download is not
  // available in an offline workstation; CI can omit this path and use its
  // normal Playwright browser cache.
  use: { baseURL: process.env.PLAYWRIGHT_BASE_URL || "http://127.0.0.1:3000", browserName: "chromium", headless: true, launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROME_PATH || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" } },
  webServer: { command: "npm run dev -- --host 127.0.0.1", url: "http://127.0.0.1:3000", reuseExistingServer: true },
});
