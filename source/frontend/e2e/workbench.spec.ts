import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "../..");
const evidence = process.env.MINGJIAN_VERIFICATION_DIR
  ? resolve(process.env.MINGJIAN_VERIFICATION_DIR)
  : resolve(root, ".runtime/verification");
mkdirSync(evidence, { recursive: true });
const credentials = JSON.parse(
  readFileSync(
    process.env.MINGJIAN_CREDENTIALS ||
      resolve(root, ".runtime/credentials.json"),
    "utf8",
  ),
);

test.afterAll(async ({ request }) => {
  const hash = (value: Buffer | string) =>
    createHash("sha256").update(value).digest("hex");
  const response = await request.get("/");
  expect(response.ok()).toBeTruthy();
  const index = await response.body();
  expect(hash(index)).toBe(
    hash(readFileSync(resolve(root, "frontend/dist/index.html"))),
  );
  const assets: Record<string, string> = {
    "frontend/dist/index.html": hash(index),
  };
  for (const match of index
    .toString("utf8")
    .matchAll(/(?:src|href)="(\/assets\/[^\"]+)"/g)) {
    const asset = await request.get(match[1]);
    expect(asset.ok()).toBeTruthy();
    const bytes = await asset.body();
    const name = "frontend/dist" + match[1];
    expect(hash(bytes)).toBe(hash(readFileSync(resolve(root, name))));
    assets[name] = hash(bytes);
  }
  const sources: Record<string, string> = {};
  function collect(folder: string) {
    for (const entry of readdirSync(resolve(root, folder), {
      withFileTypes: true,
    })) {
      const name = folder + "/" + entry.name;
      if (entry.isDirectory()) collect(name);
      else sources[name] = hash(readFileSync(resolve(root, name)));
    }
  }
  collect("frontend/src");
  writeFileSync(
    resolve(evidence, "browser-provenance.json"),
    JSON.stringify(
      {
        at: new Date().toISOString(),
        base_url: process.env.MINGJIAN_URL || "http://127.0.0.1:8181",
        served_assets_match_local_build: true,
        served_assets: assets,
        source_files: sources,
        e2e_sha256: hash(
          readFileSync(resolve(root, "frontend/e2e/workbench.spec.ts")),
        ),
      },
      null,
      2,
    ),
  );
});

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

test("全部八个工作页面加载真实数据，并保留浏览器验证截图", async ({ page }) => {
  test.setTimeout(300_000);
  const errors: string[] = [];
  const accessibilityFailures: unknown[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  for (const [path, heading, image] of [
    ["/", "决策分析工作台", "01-dashboard"],
    ["/data", "数据中心", "02-data"],
    ["/analysis", "案例分析", "03-analysis"],
    ["/counterfactual", "条件对照实验室", "04-counterfactual"],
    ["/models", "模型与全局解释", "05-models"],
    ["/diagnosis", "解释诊断", "06-diagnostics"],
    ["/reviews", "复核与证据回放", "07-review"],
    ["/experiments", "实验与证据导出", "08-experiments"],
  ]) {
    console.log("Auditing actual page:", path);
    await page.goto(path);
    await expect(
      page.getByRole("heading", { name: heading, exact: true }),
    ).toBeVisible();
    await page.waitForTimeout(1000);
    await expect(page.locator("iframe")).toHaveCount(0);
    const accessibility = await new AxeBuilder({ page })
      .setLegacyMode()
      .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
      .analyze();
    writeFileSync(
      resolve(evidence, `${image}-accessibility.json`),
      JSON.stringify(accessibility, null, 2),
    );
    accessibilityFailures.push(
      ...accessibility.violations
        .filter((v) => ["serious", "critical"].includes(v.impact || ""))
        .map((v) => ({
          page: path,
          id: v.id,
          elements: v.nodes.map((n) => n.target),
        })),
    );
    await page.screenshot({
      path: resolve(evidence, `${image}.png`),
      fullPage: true,
    });
    expect(
      await page
        .locator("body")
        .evaluate((el) => el.scrollWidth <= window.innerWidth + 1),
    ).toBeTruthy();
  }
  expect(errors).toEqual([]);
  expect(accessibilityFailures).toEqual([]);
});

test("真实树路径、TabNet掩码和条件模式有明确的证据与边界", async ({ page }) => {
  await page.route("**/api/v1/models", async (route) => {
    const response = await route.fetch();
    await new Promise((resolve) => setTimeout(resolve, 1200));
    await route.fulfill({ response });
  });
  const demo = JSON.parse(
    readFileSync(
      process.env.MINGJIAN_DEMO_CASES ||
        resolve(root, ".runtime/demo-cases.json"),
      "utf8",
    ),
  ) as Array<{ case_id: string; title: string }>;
  const tree = demo.find((c) => c.title.includes("· tree ·"))!;
  await page.goto("/analysis?case=" + tree.case_id);
  await page.getByRole("tab", { name: "模型原生解释" }).click();
  await expect(page.getByText("到达叶节点", { exact: true })).toBeVisible();
  await page.screenshot({
    path: resolve(evidence, "11-actual-tree-path.png"),
    fullPage: true,
  });
  await page.unrouteAll({ behavior: "wait" });
  const tabnet = demo.find((c) => c.title.includes("· tabnet ·"))!;
  await page.goto("/analysis?case=" + tabnet.case_id);
  await page.getByRole("tab", { name: "注意力", exact: true }).click();
  await expect(
    page.getByRole("img", { name: "TabNet真实逐步骤特征注意力" }),
  ).toBeVisible();
  await page.screenshot({
    path: resolve(evidence, "12-actual-tabnet-masks.png"),
    fullPage: true,
  });
  const xgb = demo.find((c) =>
    c.title.includes("· credit · xgboost · 边界复核"),
  )!;
  await page.goto("/counterfactual?case=" + xgb.case_id);
  await expect(
    page.getByRole("heading", { name: "候选方案", exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: resolve(evidence, "13-actual-counterfactuals.png"),
    fullPage: true,
  });
  const modeControl = page.getByRole("combobox", { name: "对照模式" });
  await page
    .locator(".ant-select")
    .filter({ has: modeControl })
    .locator(".ant-select-selector")
    .click();
  await expect(modeControl).toHaveAttribute("aria-expanded", "true");
  await page
    .locator(".ant-select-dropdown:visible")
    .getByText("当前行动检查", { exact: true })
    .click();
  await page.getByRole("button", { name: "生成条件对照", exact: true }).click();
  await expect(
    page.getByText("当前没有可执行变量", { exact: true }),
  ).toBeVisible({ timeout: 60_000 });
  const datasets = await (await page.request.get("/api/v1/datasets")).json();
  const bank = datasets.find((d: { task: string }) => d.task === "bank");
  const datasetControl = page.getByRole("combobox", { name: "当前数据版本" });
  await page
    .locator(".ant-select")
    .filter({ has: datasetControl })
    .locator(".ant-select-selector")
    .click();
  await page
    .locator(".ant-select-dropdown:visible")
    .getByText(bank.name, { exact: true })
    .click();
  await expect(page).not.toHaveURL(/case=/);
  await expect(
    page
      .locator(".ant-select")
      .filter({ has: datasetControl })
      .locator(".ant-select-selection-item"),
  ).toHaveText(bank.name);
});

test("从真实留出记录建立案例，预测、异步解释、回放和证据导出", async ({
  page,
}) => {
  await page.goto("/analysis");
  await page.getByRole("button", { name: "新建案例", exact: true }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  const title = "浏览器验收 · 真实D_gate记录 · " + Date.now();
  await page.getByLabel("案例名称", { exact: true }).fill(title);
  await expect(
    page.getByRole("button", { name: "保存并进入分析" }),
  ).toBeEnabled();
  await page.getByRole("button", { name: "保存并进入分析" }).click();
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
  await page
    .locator(".analysis-toolbar")
    .getByRole("button", { name: "运行预测", exact: true })
    .click();
  await expect(page.getByText("目标概率", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "生成完整解释", exact: true }).click();
  await expect(page.getByText("解释已计算", { exact: true })).toBeVisible({
    timeout: 120_000,
  });
  await expect(
    page.getByRole("img", { name: "当前案例概率空间SHAP贡献" }),
  ).toBeVisible();
  await page.screenshot({
    path: resolve(evidence, "09-browser-case-explanation.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "导出证据", exact: true }).click();
  const link = page.getByRole("link", { name: "下载案例证据包" });
  await expect(link).toBeVisible({ timeout: 60_000 });
  const response = await page.request.get((await link.getAttribute("href"))!);
  expect(response.status()).toBe(200);
  expect(response.headers()["content-type"]).toContain("application/zip");
  writeFileSync(
    resolve(evidence, "browser-case-evidence.zip"),
    await response.body(),
  );
  await page.getByRole("button", { name: "进入复核", exact: true }).click();
  await page.getByRole("button", { name: "重新推理核对" }).click();
  await expect(
    page.getByText("冻结模型重新推理与原快照一致").first(),
  ).toBeVisible();
  const comment =
    "浏览器验收：已核对冻结模型、解释因素与历史记录，追加人工复核意见。";
  await page.getByRole("textbox", { name: "复核依据" }).fill(comment);
  await page.getByRole("button", { name: "保存复核意见", exact: true }).click();
  await expect(
    page.getByText("复核意见已追加保存", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText(comment, { exact: true })).toBeVisible();
});

test("桌面工作台可访问性审计与移动屏幕布局", async ({ page }) => {
  await expect(page.locator("iframe")).toHaveCount(0);
  const results = await new AxeBuilder({ page })
    .setLegacyMode()
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  writeFileSync(
    resolve(evidence, "accessibility-dashboard.json"),
    JSON.stringify(results, null, 2),
  );
  expect(
    results.violations.filter((item) =>
      ["critical", "serious"].includes(item.impact || ""),
    ),
  ).toEqual([]);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "决策分析工作台" }),
  ).toBeVisible();
  await page.screenshot({
    path: resolve(evidence, "10-mobile-dashboard.png"),
    fullPage: true,
  });
  expect(
    await page
      .locator("body")
      .evaluate((el) => el.scrollWidth <= window.innerWidth + 1),
  ).toBeTruthy();
});

test("CSV坏行精确定位到字段与文件行号，失败导入不产生数据版本", async ({
  page,
}) => {
  const before = await (await page.request.get("/api/v1/datasets")).json();
  const credit = before.find((d: { task: string }) => d.task === "credit");
  const header = (
    await (
      await page.request.get(`/api/v1/datasets/${credit.id}/template`)
    ).text()
  ).trim();
  const fields = header.split(",");
  const values = fields.map((field) => {
    if (field === "BILL_AMT1") return "broken";
    if (field === "LIMIT_BAL") return "10000";
    if (field === "AGE") return "30";
    if (["SEX", "MARRIAGE"].includes(field)) return "1";
    if (field === "EDUCATION") return "2";
    return "0";
  });
  await page.goto("/data");
  await page.locator('input[type="file"]').setInputFiles({
    name: "invalid-validation-fixture.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(header + "\n" + values.join(",") + "\n"),
  });
  await expect(
    page.getByRole("heading", { name: "导入校验结果", exact: true }),
  ).toBeVisible();
  const table = page.getByRole("table").filter({
    has: page.getByRole("columnheader", { name: "校验问题", exact: true }),
  });
  const row = table.getByRole("row").filter({ hasText: "BILL_AMT1" });
  await expect(row.getByRole("cell", { name: "2", exact: true })).toBeVisible();
  await expect(
    row.getByRole("cell", { name: "不是合法数值", exact: true }),
  ).toBeVisible();
  const after = await (await page.request.get("/api/v1/datasets")).json();
  expect(after.map((d: { id: string }) => d.id).sort()).toEqual(
    before.map((d: { id: string }) => d.id).sort(),
  );
});

test("V2 comparison with actual worker",async({page})=>{
const demo=JSON.parse(readFileSync(resolve(root,".runtime/demo-cases.json"),"utf8"))
const x=demo.find((c:{title:string})=>c.title.includes("· credit · xgboost · 边界复核"))
await page.goto("/counterfactual?case="+x.case_id)
await page.getByText("V2 自适应稳健搜索",{exact:true}).click()
await page.getByText("V2 与 C5 同条件比较",{exact:true}).click()
const reply=page.waitForResponse(r=>r.url().endsWith("/counterfactuals")&&r.request().method()==="POST")
await page.getByRole("button",{name:"生成条件对照",exact:true}).click()
const res=await reply
expect(res.status()).toBe(202)
const id=(await res.json()).id
await expect.poll(async()=> (await (await page.request.get("/api/v1/jobs/"+id)).json()).state,{timeout:120000}).toBe("succeeded")
await page.evaluate(()=>window.scrollTo(0,0))
await expect(page.getByText("V2 · 可达性与可靠性",{exact:true})).toBeVisible({timeout:120000})
await expect(page.getByText("C5",{exact:true}).first()).toBeVisible()
for(const width of [1440,768,390]){
await page.setViewportSize({width,height:900})
await page.waitForTimeout(500)
await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth-innerWidth),{timeout:5000}).toBeLessThanOrEqual(0)
await page.screenshot({path:resolve(evidence,"compare-"+width+".png"),fullPage:true})
}
})
