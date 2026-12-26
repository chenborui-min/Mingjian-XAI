import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "../..");
const credentials = JSON.parse(
  readFileSync(
    process.env.MINGJIAN_CREDENTIALS ||
      resolve(root, ".runtime/credentials.json"),
    "utf8",
  ),
);

const pages: Array<[string, string]> = [
  ["/", "决策分析工作台"],
  ["/data", "数据中心"],
  ["/analysis", "案例分析"],
  ["/counterfactual", "条件对照实验室"],
  ["/models", "模型与全局解释"],
  ["/diagnosis", "解释诊断"],
  ["/reviews", "复核与证据回放"],
  ["/experiments", "实验与证据导出"],
];

const viewports = [
  { name: "phone", width: 390, height: 844 },
  { name: "tablet", width: 768, height: 1024 },
];

for (const vp of viewports) {
  test.describe(`响应式布局 · ${vp.name} ${vp.width}×${vp.height}`, () => {
    test.use({ viewport: { width: vp.width, height: vp.height } });

    test.beforeEach(async ({ page }) => {
      await page.addInitScript(() =>
        localStorage.setItem("mingjian.demoTour", "v1"),
      );
      await page.goto("/");
      await page.getByLabel("账号").fill("admin");
      await page
        .getByLabel("密码", { exact: true })
        .fill(credentials.admin.password);
      await page.getByRole("button", { name: "进入工作台" }).click();
      await expect(
        page.getByRole("heading", { name: "决策分析工作台" }),
      ).toBeVisible();
    });

    test("八个页面无横向溢出且标题可见", async ({ page }) => {
      for (const [path, heading] of pages) {
        await page.goto(path);
        await expect(page.getByRole("heading", { name: heading })).toBeVisible();
        const overflow = await page.evaluate(() => ({
          sw: document.documentElement.scrollWidth,
          iw: window.innerWidth,
        }));
        expect(
          overflow.sw,
          `${path} scrollWidth ${overflow.sw} > innerWidth ${overflow.iw}`,
        ).toBeLessThanOrEqual(overflow.iw + 1);
      }
    });
  });
}
