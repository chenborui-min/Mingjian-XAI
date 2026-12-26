// 公开演示版（GitHub Pages 静态托管）使用的只读数据层。
// 数据由 scripts/export_static_demo.py 从真实本地系统导出，不伪造预测结果。
export class StaticApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

export function isStaticDemo(): boolean {
  return import.meta.env.VITE_STATIC_DEMO === "1";
}

/* eslint-disable @typescript-eslint/no-explicit-any */
let fixturePromise: Promise<any> | null = null;

async function loadFixture(): Promise<any> {
  if (!fixturePromise) {
    fixturePromise = fetch(import.meta.env.BASE_URL + "demo-data.json").then(
      (r) => {
        if (!r.ok)
          throw new StaticApiError(
            503,
            "demo_unavailable",
            "公开演示数据加载失败，请刷新重试。",
          );
        return r.json().then((d: { templates?: Record<string, string> }) => {
          templateIds = Object.keys(d.templates || {});
          return d;
        });
      },
    );
  }
  return fixturePromise;
}

export async function staticRequest<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const data = await loadFixture();
  const method = (options.method || "GET").toUpperCase();
  const [p, qs] = path.split("?");
  const q = new URLSearchParams(qs || "");

  if (method !== "GET") {
    if (p === "/auth/login") return data.user as T;
    if (p === "/auth/logout") return { ok: true } as T;
    if (p === "/datasets/imports" || p === "/datasets/downloads")
      throw new StaticApiError(
        403,
        "read_only",
        "公开演示版为只读：数据导入/下载请在本地完整版中体验。",
      );
    throw new StaticApiError(
      403,
      "read_only",
      "公开演示版为只读：新建案例、运行预测、生成解释、提交复核与导出，请在本地完整版中体验。",
    );
  }
  if (p === "/auth/session") return data.user as T;
  if (p === "/datasets") return data.datasets as T;
  if (p === "/models") return data.models as T;
  if (p === "/overview") return data.overview as T;
  if (p === "/cases") return data.cases as T;
  if (p === "/jobs") return [] as T;
  if (p === "/experiments") return data.experiments as T;
  if (p === "/policies") return data.policies as T;

  let m = p.match(/^\/cases\/([^/]+)\/trace$/);
  if (m) {
    const x = data.traces[m[1]];
    if (x) return x as T;
    throw new StaticApiError(
      404,
      "not_found",
      "公开演示版没有该案例的回放记录。",
    );
  }
  m = p.match(/^\/cases\/([^/]+)$/);
  if (m) {
    const x = data.case_details[m[1]];
    if (x) return x as T;
    throw new StaticApiError(404, "not_found", "公开演示版没有这个案例。");
  }
  m = p.match(/^\/experiments\/([^/]+)$/);
  if (m) {
    const x = data.experiment_details[m[1]];
    if (x) return x as T;
    throw new StaticApiError(
      404,
      "not_found",
      "公开演示版仅内置部分实验明细，完整实验请在本地完整版查看。",
    );
  }
  m = p.match(/^\/datasets\/([^/]+)\/records$/);
  if (m) {
    const r = data.records[m[1]];
    if (!r)
      throw new StaticApiError(404, "not_found", "公开演示版没有这份数据的记录。");
    const off = Number(q.get("offset") || 0) || 0;
    const lim = Number(q.get("limit") || 10) || 10;
    return {
      total: r.total,
      split: r.split,
      items: r.items.slice(off, off + lim),
    } as T;
  }
  m = p.match(/^\/jobs\/([^/]+)$/);
  if (m) return { id: m[1], state: "succeeded", progress: 1 } as T;

  throw new StaticApiError(
    404,
    "not_found",
    "公开演示版没有这个接口：" + p,
  );
}

let templateIds: string[] = [];

export function templateUrl(datasetId: string): string {
  return isStaticDemo() && templateIds.includes(datasetId)
    ? import.meta.env.BASE_URL + "demo-data/template-" + datasetId + ".csv"
    : "/api/v1/datasets/" + datasetId + "/template";
}
