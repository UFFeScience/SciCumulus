import { defineConfig } from "@playwright/test";

// The browser tests run against `scicumulus ui` on a fresh copy of e2e/demo with two executions
// (see e2e/serve.py). Locally they use the installed Google Chrome; set E2E_BROWSER=chromium after
// `npx playwright install chromium` to use Playwright's own build instead.
const port = 8766;

export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  fullyParallel: false,
  workers: 1,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    channel: process.env.E2E_BROWSER === "chromium" ? undefined : "chrome",
    viewport: { width: 1280, height: 900 },
    trace: "retain-on-failure",
  },
  webServer: {
    command: `uv run python e2e/serve.py --port ${port}`,
    url: `http://127.0.0.1:${port}/api/info`,
    timeout: 120_000,
    reuseExistingServer: false,
    stdout: "pipe",
  },
});
