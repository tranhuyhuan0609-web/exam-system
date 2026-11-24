import {
  ApiRequestError,
  apiFetch,
  hasAuthToken,
  isDemoModeClient,
  type ProblemDetail,
} from "./auth-client";

export interface WorkspaceCallOptions {
  url: string;
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  json?: unknown;
  formData?: FormData;
  fetchFn?: typeof fetch;
  apiBase?: string;
  isDemoMode?: boolean;
  redirectOn401?: boolean;
  timeoutMs?: number;
  signal?: AbortSignal;
}

export type WorkspaceCallResult<T = unknown> =
  | { ok: true; data?: T; skippedOffline?: boolean }
  | { ok: false; status: number; error: string; problem: ProblemDetail };

export type WorkspaceBlobResult =
  | {
      ok: true;
      blob: Blob;
      filename: string | null;
      headers: Headers;
    }
  | { ok: false; status: number; error: string; problem: ProblemDetail };

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(value: string | null | undefined): value is string {
  return typeof value === "string" && UUID_PATTERN.test(value.trim());
}

export function shouldHydrateLive(options: {
  hasInitialData: boolean;
  apiBase?: string;
  isDemoMode?: boolean;
  entityIds?: ReadonlyArray<string | null | undefined>;
}): boolean {
  if (options.hasInitialData) return false;
  if (options.apiBase === "__OFFLINE__") return false;
  if (isDemoModeClient(options.isDemoMode)) return false;
  if (!hasAuthToken()) return false;
  if (options.entityIds && options.entityIds.length > 0) {
    return options.entityIds.every((id) => isUuid(id));
  }
  return true;
}

export function shouldSyncLiveEntity(options: {
  fetchFn?: typeof fetch;
  apiBase?: string;
  isDemoMode?: boolean;
  entityIds?: ReadonlyArray<string | null | undefined>;
}): boolean {
  if (options.apiBase === "__OFFLINE__") return false;
  if (options.fetchFn) return true;
  if (isDemoModeClient(options.isDemoMode)) return false;
  if (!hasAuthToken()) return false;
  if (options.entityIds && options.entityIds.length > 0) {
    return options.entityIds.every((id) => isUuid(id));
  }
  return true;
}

export async function workspaceCall<T = unknown>({
  url,
  method = "POST",
  json,
  formData,
  fetchFn,
  apiBase = "",
  isDemoMode,
  redirectOn401 = true,
  timeoutMs,
  signal,
}: WorkspaceCallOptions): Promise<WorkspaceCallResult<T>> {
  const caller = fetchFn ?? (typeof fetch === "function" ? fetch : null);
  if (!caller || apiBase === "__OFFLINE__") {
    return { ok: true, skippedOffline: true };
  }

  const effectiveSignal =
    signal ??
    (typeof timeoutMs === "number" &&
    timeoutMs > 0 &&
    typeof AbortSignal !== "undefined" &&
    typeof AbortSignal.timeout === "function"
      ? AbortSignal.timeout(timeoutMs)
      : undefined);

  try {
    const res = await apiFetch(`${apiBase}${url}`, {
      method,
      fetchFn: caller,
      ...(formData !== undefined ? { body: formData } : { json }),
      ...(effectiveSignal ? { signal: effectiveSignal } : {}),
      redirectOn401,
      throwOnError: true,
    });
    const contentType = res.headers?.get?.("content-type") ?? "";
    if (contentType.includes("json")) {
      const data = (await res.json()) as T;
      return { ok: true, data };
    }
    const text = typeof res.text === "function" ? await res.text() : "";
    if (text.trim().startsWith("{") || text.trim().startsWith("[")) {
      try {
        return { ok: true, data: JSON.parse(text) as T };
      } catch {
        return { ok: true, data: text as unknown as T };
      }
    }
    return { ok: true, data: (text || undefined) as T | undefined };
  } catch (error) {
    if (error instanceof ApiRequestError) {
      return {
        ok: false,
        status: error.status,
        error: error.message,
        problem: error.problem,
      };
    }
    if (isDemoModeClient(isDemoMode)) {
      return { ok: true, skippedOffline: true };
    }
    const networkProblem: ProblemDetail = {
      status: 0,
      title: "Network Error",
      detail: "Không thể kết nối tới máy chủ Backend API (/api/v1).",
    };
    return {
      ok: false,
      status: 0,
      error: "[Network Error] Không thể kết nối tới máy chủ Backend API (/api/v1).",
      problem: networkProblem,
    };
  }
}

function parseContentDispositionFilename(header: string | null | undefined): string | null {
  if (!header) return null;
  const utfMatch = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (utfMatch?.[1]) {
    try {
      return decodeURIComponent(utfMatch[1].trim());
    } catch {
      return utfMatch[1].trim();
    }
  }
  const plainMatch = /filename="?([^";]+)"?/i.exec(header);
  return plainMatch?.[1]?.trim() || null;
}

export async function workspaceDownloadBlob({
  url,
  fetchFn,
  apiBase = "",
  redirectOn401 = false,
  timeoutMs,
}: {
  url: string;
  fetchFn?: typeof fetch;
  apiBase?: string;
  redirectOn401?: boolean;
  timeoutMs?: number;
}): Promise<WorkspaceBlobResult> {
  const caller = fetchFn ?? (typeof fetch === "function" ? fetch : null);
  if (!caller || apiBase === "__OFFLINE__") {
    return {
      ok: false,
      status: 0,
      error: "Đang ngoại tuyến — không thể tải tệp từ máy chủ.",
      problem: { status: 0, title: "Offline", detail: "Đang ngoại tuyến." },
    };
  }

  const effectiveSignal =
    typeof timeoutMs === "number" &&
    timeoutMs > 0 &&
    typeof AbortSignal !== "undefined" &&
    typeof AbortSignal.timeout === "function"
      ? AbortSignal.timeout(timeoutMs)
      : undefined;

  try {
    const res = await apiFetch(`${apiBase}${url}`, {
      method: "GET",
      fetchFn: caller,
      ...(effectiveSignal ? { signal: effectiveSignal } : {}),
      redirectOn401,
      throwOnError: true,
    });
    const blob = await res.blob();
    const filename = parseContentDispositionFilename(res.headers?.get?.("content-disposition"));
    return { ok: true, blob, filename, headers: res.headers };
  } catch (error) {
    if (error instanceof ApiRequestError) {
      return {
        ok: false,
        status: error.status,
        error: error.message,
        problem: error.problem,
      };
    }
    return {
      ok: false,
      status: 0,
      error: "Không thể tải tệp từ máy chủ Backend API.",
      problem: { status: 0, title: "Network Error", detail: "Lỗi kết nối khi tải tệp." },
    };
  }
}

export interface TaxonomyPageResponse<TNode> {
  readonly items?: readonly TNode[];
  readonly next_cursor?: string | null;
  readonly has_more?: boolean;
}

/**
 * Load every visible taxonomy node across paginated cursor pages so UI selectors and
 * bank badges never drop Toán 12 / Vật lí nodes beyond page 1 (backend limit=100).
 */
export async function fetchAllTaxonomyNodes<TNode>({
  fetchFn,
  apiBase = "",
  limit = 100,
  maxPages = 30,
}: {
  fetchFn?: typeof fetch;
  apiBase?: string;
  limit?: number;
  maxPages?: number;
}): Promise<{ ok: boolean; items: TNode[]; error?: string }> {
  const allItems: TNode[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < maxPages; page += 1) {
    const query: string = cursor
      ? `/api/v1/taxonomy/nodes?limit=${limit}&cursor=${encodeURIComponent(cursor)}`
      : `/api/v1/taxonomy/nodes?limit=${limit}`;
    const res: WorkspaceCallResult<TaxonomyPageResponse<TNode>> = await workspaceCall<
      TaxonomyPageResponse<TNode>
    >({
      url: query,
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    if (!res.ok) {
      return { ok: false, items: allItems, error: res.error };
    }
    const batch = res.data?.items ?? [];
    allItems.push(...batch);
    if (!res.data?.has_more || !res.data.next_cursor || batch.length === 0) {
      break;
    }
    cursor = res.data.next_cursor;
  }
  return { ok: true, items: allItems };
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  if (typeof window === "undefined" || typeof document === "undefined" || typeof URL.createObjectURL !== "function") {
    return;
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 1500);
}
