import { isStaticDemo, staticRequest, StaticApiError } from "./staticApi";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
    public requestId?: string,
  ) {
    super(message);
  }
}
export function csrfToken() {
  return (
    document.cookie
      .split("; ")
      .find((v) => v.startsWith("mingjian_v2_csrf="))
      ?.split("=")[1] || ""
  );
}
export async function api<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  if (isStaticDemo()) {
    try {
      return await staticRequest<T>(path, options);
    } catch (e) {
      if (e instanceof StaticApiError)
        throw new ApiError(e.status, e.code, e.message);
      throw e;
    }
  }
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData))
    headers.set("Content-Type", "application/json");
  if (options.method && options.method !== "GET") {
    headers.set("X-CSRF-Token", csrfToken());
    if (!headers.has("Idempotency-Key"))
      headers.set("Idempotency-Key", crypto.randomUUID());
  }
  const response = await fetch("/api/v1" + path, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  const data = await response.json().catch(() => null);
  if (!response.ok)
    throw new ApiError(
      response.status,
      data?.error?.code || "network_error",
      data?.error?.message || "服务连接失败",
      data?.error?.details,
      data?.request_id,
    );
  return data as T;
}
export const post = <T>(path: string, data: unknown) =>
  api<T>(path, { method: "POST", body: JSON.stringify(data) });
export const pct = (v: number | undefined, d = 1) =>
  v === undefined ? "—" : (v * 100).toFixed(d) + "%";
export const short = (v: string) => v.slice(0, 8);
export const date = (v: string) =>
  new Date(v).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
export const terminal = (s: string) =>
  ["succeeded", "failed", "cancelled", "timeout", "interrupted"].includes(s);
