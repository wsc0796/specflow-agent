import { defineConfig } from "@playwright/test";
import os from "node:os";
import path from "node:path";
const artifacts =
  process.env.SPECFLOW_UI_ARTIFACTS ??
  path.join(os.tmpdir(), "specflow-ios-ui");
export default defineConfig({
  testDir: ".",
  testMatch: "workbench.spec.ts",
  workers: 1,
  retries: 0,
  timeout: 60000,
  outputDir: path.join(artifacts, "test-results"),
  reporter: [
    ["list"],
    ["json", { outputFile: path.join(artifacts, "results.json") }],
  ],
  use: {
    channel: "chrome",
    headless: true,
    baseURL: "http://127.0.0.1:5377/app/",
    viewport: { width: 1440, height: 1000 },
    trace: "on",
  },
  webServer: {
    command: "npx vite preview --config ui-verification/vite.config.mjs",
    url: "http://127.0.0.1:5377/__mock/identity",
    reuseExistingServer: true,
    timeout: 30000,
  },
});
