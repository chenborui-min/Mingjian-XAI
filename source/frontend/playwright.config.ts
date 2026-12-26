import { defineConfig } from "@playwright/test";
import { existsSync } from "node:fs";
import { resolve } from "node:path";

const evidence = resolve(
  process.env.MINGJIAN_VERIFICATION_DIR || "../.runtime/verification",
);

const executablePath =
  process.env.MINGJIAN_BROWSER ||
  [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  ].find(existsSync);

export default defineConfig({
  testDir: "./e2e",
  timeout: 180_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  outputDir: resolve(evidence, "browser-artifacts"),
  reporter: [
    ["list"],
    [
      "html",
      {
        outputFolder: resolve(evidence, "playwright-report"),
        open: "never",
      },
    ],
    ["json", { outputFile: resolve(evidence, "playwright-results.json") }],
  ],
  use: {
    actionTimeout: 20_000,
    navigationTimeout: 30_000,
    baseURL: process.env.MINGJIAN_URL || "http://127.0.0.1:8181",
    viewport: { width: 1440, height: 1000 },
    locale: "zh-CN",
    reducedMotion: "reduce",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    launchOptions: executablePath ? { executablePath } : {},
  },
});
