"use client";

import React, { useCallback, useEffect, useState } from "react";
import { hasAuthToken } from "@/lib/auth-client";
import { workspaceCall } from "@/lib/workspace-api";

export interface SourcesLiveIngestPanelProps {
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
}

interface CrawlerSourceListItem {
  readonly id: string;
  readonly name: string;
  readonly base_uri: string | null;
  readonly adapter_key: string | null;
  readonly rights_status: string;
  readonly policy_status: string;
  readonly allowed_domains: readonly string[];
  readonly url_count?: number;
  readonly last_fetched_at?: string | null;
}

interface CrawlerSourceListResponse {
  readonly total: number;
  readonly items: readonly CrawlerSourceListItem[];
}

interface SiteAdapterOption {
  readonly adapter_key: string;
  readonly name: string;
  readonly base_url: string;
  readonly parser: string;
  readonly seed_count: number;
  readonly refresh_days: number;
  readonly allowed_domain: string;
}

interface SiteCrawlResponsePayload {
  readonly source_id: string;
  readonly queued_count: number;
  readonly queued: readonly string[];
}

interface DiscoverResponsePayload {
  readonly source_id: string;
  readonly url: string;
  readonly http_status: number;
  readonly found: number;
  readonly queued_count: number;
  readonly queued: readonly string[];
  readonly already_known: number;
  readonly drift_detected: boolean;
}

interface CrawlerFetchResult {
  readonly source_id: string;
  readonly url: string;
  readonly http_status: number;
  readonly extracted_count: number;
  readonly created_count: number;
  readonly duplicate_count: number;
  readonly skipped: ReadonlyArray<{ readonly label: string; readonly reason: string }>;
  readonly drift_detected: boolean;
  readonly source_policy_status: string;
  readonly warnings: readonly string[];
}

interface DriveFetchResult {
  readonly connection_id: string;
  readonly folder_id: string;
  readonly listed: number;
  readonly created_question_count: number;
  readonly content_item_count: number;
  readonly files: ReadonlyArray<{
    readonly drive_file_id: string;
    readonly name: string;
    readonly kind: string;
    readonly reason: string | null;
    readonly question_ids: readonly string[];
    readonly unresolved_questions: number;
    readonly content_item_id: string | null;
  }>;
}

export function SourcesLiveIngestPanel({ fetchFn, apiBase = "" }: SourcesLiveIngestPanelProps) {
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Crawler states
  const [crawlerSources, setCrawlerSources] = useState<readonly CrawlerSourceListItem[]>([]);
  const [siteAdapters, setSiteAdapters] = useState<readonly SiteAdapterOption[]>([]);
  const [loadingSources, setLoadingSources] = useState(false);
  const [crawlerSourceId, setCrawlerSourceId] = useState("");
  const [newCrawlerName, setNewCrawlerName] = useState("");
  const [newCrawlerDomain, setNewCrawlerDomain] = useState("");
  const [newCrawlerAdapter, setNewCrawlerAdapter] = useState("web_html_v1");
  const [crawlUrl, setCrawlUrl] = useState("");
  const [crawlMaxQ, setCrawlMaxQ] = useState(20);
  const [crawlRunning, setCrawlRunning] = useState(false);
  const [crawlResult, setCrawlResult] = useState<CrawlerFetchResult | null>(null);
  const [siteCrawlResult, setSiteCrawlResult] = useState<SiteCrawlResponsePayload | null>(null);
  const [discoverResult, setDiscoverResult] = useState<DiscoverResponsePayload | null>(null);

  const loadCrawlerSources = useCallback(async () => {
    if (apiBase === "__OFFLINE__" || (!hasAuthToken() && !fetchFn)) return;
    setLoadingSources(true);
    const [sourcesRes, adaptersRes] = await Promise.all([
      workspaceCall<CrawlerSourceListResponse>({
        url: "/api/v1/crawler/sources?limit=200",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      }),
      workspaceCall<readonly SiteAdapterOption[]>({
        url: "/api/v1/crawler/sources/site-adapters",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      }),
    ]);
    setLoadingSources(false);
    if (sourcesRes.ok && Array.isArray(sourcesRes.data?.items)) {
      setCrawlerSources(sourcesRes.data.items);
      const firstSource = sourcesRes.data.items[0];
      if (firstSource) {
        setCrawlerSourceId((curr) => curr || firstSource.id);
      }
    }
    if (adaptersRes.ok && Array.isArray(adaptersRes.data)) {
      setSiteAdapters(adaptersRes.data);
    }
  }, [apiBase, fetchFn]);

  useEffect(() => {
    void loadCrawlerSources();
  }, [loadCrawlerSources]);

  const handleAdapterChange = (adapterKey: string) => {
    setNewCrawlerAdapter(adapterKey);
    const matched = siteAdapters.find((a) => a.adapter_key === adapterKey);
    if (matched) {
      setNewCrawlerName(matched.name);
      setNewCrawlerDomain(matched.allowed_domain);
    }
  };

  // Google Drive states
  const [driveConnId, setDriveConnId] = useState("");
  const [newDriveName, setNewDriveName] = useState("");
  const [newDriveVaultRef, setNewDriveVaultRef] = useState("vault://drive/public-folder");
  const [driveFolderId, setDriveFolderId] = useState("");
  const [driveMode, setDriveMode] = useState<"AUTO" | "QUESTIONS" | "DOCUMENTS">("AUTO");
  const [driveMaxFiles, setDriveMaxFiles] = useState(20);
  const [driveRunning, setDriveRunning] = useState(false);
  const [driveResult, setDriveResult] = useState<DriveFetchResult | null>(null);

  const handleRegisterCrawlerSource = async (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    if (!newCrawlerName.trim() || !newCrawlerDomain.trim()) {
      setErrorMsg("Nhập tên nguồn và domain hợp lệ để tạo Crawler Source.");
      return;
    }
    const matchedAdapter = siteAdapters.find((a) => a.adapter_key === newCrawlerAdapter);
    const baseUri = matchedAdapter?.base_url || `https://${newCrawlerDomain.trim()}/`;
    setCrawlRunning(true);
    const res = await workspaceCall<{ id: string }>({
      url: "/api/v1/crawler/sources",
      method: "POST",
      json: {
        name: newCrawlerName.trim(),
        base_uri: baseUri,
        allowed_domains: [newCrawlerDomain.trim()],
        allowed_path_prefixes: ["/"],
        rights_status: "LICENSED",
        adapter_key: newCrawlerAdapter,
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setCrawlRunning(false);
    if (!res.ok) {
      setErrorMsg(res.error);
      return;
    }
    if (res.data?.id) {
      setCrawlerSourceId(res.data.id);
      void loadCrawlerSources();
    }
  };

  const handleRunCrawlerFetch = async (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    setCrawlResult(null);
    setSiteCrawlResult(null);
    setDiscoverResult(null);
    if (!crawlerSourceId.trim() || !crawlUrl.trim()) {
      setErrorMsg("Cần chọn hoặc nhập `source_id` (UUID) và `url` trang đích để chạy Fetch & Import.");
      return;
    }
    setCrawlRunning(true);
    const res = await workspaceCall<CrawlerFetchResult>({
      url: `/api/v1/crawler/sources/${encodeURIComponent(crawlerSourceId.trim())}/fetch-and-import`,
      method: "POST",
      json: { url: crawlUrl.trim(), max_questions: crawlMaxQ },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setCrawlRunning(false);
    if (!res.ok) {
      setErrorMsg(res.error);
      return;
    }
    if (res.data) {
      setCrawlResult(res.data);
      void loadCrawlerSources();
    }
  };

  const handleRunDiscoverListing = async () => {
    setErrorMsg(null);
    setDiscoverResult(null);
    if (!crawlerSourceId.trim() || !crawlUrl.trim()) {
      setErrorMsg("Cần chọn `source_id` và nhập URL trang mục lục để quét link (`discover`).");
      return;
    }
    setCrawlRunning(true);
    const res = await workspaceCall<DiscoverResponsePayload>({
      url: `/api/v1/crawler/sources/${encodeURIComponent(crawlerSourceId.trim())}/discover`,
      method: "POST",
      json: { url: crawlUrl.trim() },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setCrawlRunning(false);
    if (!res.ok) {
      setErrorMsg(res.error);
      return;
    }
    if (res.data) {
      setDiscoverResult(res.data);
      void loadCrawlerSources();
    }
  };

  const handleRunSiteCrawl = async () => {
    setErrorMsg(null);
    setSiteCrawlResult(null);
    if (!crawlerSourceId.trim()) {
      setErrorMsg("Vui lòng chọn nguồn Site Adapter trước khi kích hoạt quét toàn bộ Seed.");
      return;
    }
    setCrawlRunning(true);
    const res = await workspaceCall<SiteCrawlResponsePayload>({
      url: `/api/v1/crawler/sources/${encodeURIComponent(crawlerSourceId.trim())}/site-crawl`,
      method: "POST",
      json: { seed_urls: null },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setCrawlRunning(false);
    if (!res.ok) {
      const policyCode = res.problem?.extensions?.policy_code;
      setErrorMsg(
        policyCode === "NO_SITE_ADAPTER"
          ? "Nguồn này dùng `web_html_v1`, chưa cấu hình Site Adapter YAML (VietJack/loigiaihay/hoc247/tuyensinh247). Hãy dùng Fetch & Import từng URL."
          : res.error,
      );
      return;
    }
    if (res.data) {
      setSiteCrawlResult(res.data);
      void loadCrawlerSources();
    }
  };

  const handleConnectDrive = async (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    if (!newDriveName.trim() || !newDriveVaultRef.trim()) {
      setErrorMsg("Nhập tên kết nối và secret_vault_ref (VD: vault://... hoặc env:DRIVE_TOKEN).");
      return;
    }
    setDriveRunning(true);
    const res = await workspaceCall<{ id: string }>({
      url: "/api/v1/integrations/google-drive/connect",
      method: "POST",
      json: {
        name: newDriveName.trim(),
        secret_vault_ref: newDriveVaultRef.trim(),
        rights_status: "OWNED",
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setDriveRunning(false);
    if (!res.ok) {
      setErrorMsg(res.error);
      return;
    }
    if (res.data?.id) setDriveConnId(res.data.id);
  };

  const handleRunDriveFetch = async (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    setDriveResult(null);
    if (!driveConnId.trim() || !driveFolderId.trim()) {
      setErrorMsg("Cần nhập `connection_id` (UUID) và `folder_id` Google Drive.");
      return;
    }
    setDriveRunning(true);
    const res = await workspaceCall<DriveFetchResult>({
      url: `/api/v1/drive/connections/${encodeURIComponent(driveConnId.trim())}/fetch-and-import`,
      method: "POST",
      json: {
        folder_id: driveFolderId.trim(),
        mode: driveMode,
        max_files: driveMaxFiles,
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setDriveRunning(false);
    if (!res.ok) {
      setErrorMsg(res.error);
      return;
    }
    if (res.data) setDriveResult(res.data);
  };

  return (
    <section
      data-testid="sources-live-ingest-panel"
      className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-5"
    >
      <div>
        <span className="text-[11px] font-bold uppercase tracking-wider text-indigo-700">
          Live Acquisition · A02 Web Fetch &amp; A03 Google Drive Auto-Ingest
        </span>
        <h2 className="mt-1 text-base font-extrabold text-slate-900">
          Chạy thu thập &amp; AI giải tự động về Kho Nháp (DRAFT)
        </h2>
        <p className="mt-0.5 text-xs text-slate-600">
          Chỉ sử dụng với nguồn có bản quyền <code>OWNED / LICENSED</code>. Mọi câu hỏi đều đi qua{" "}
          <code>AiSolver</code> và vào trạng thái <code>DRAFT</code> (không tự động publish).
        </p>
      </div>

      {errorMsg && (
        <div
          role="alert"
          data-testid="sources-live-ingest-error"
          className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-semibold text-rose-900"
        >
          {errorMsg}
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* A02 Crawler Live Fetch */}
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3">
          <h3 className="text-sm font-extrabold text-slate-900">1. A02 Web Fetch &amp; Import</h3>

          <form onSubmit={handleRegisterCrawlerSource} className="grid grid-cols-1 gap-2 sm:grid-cols-4">
            <input
              type="text"
              value={newCrawlerName}
              onChange={(e) => setNewCrawlerName(e.target.value)}
              placeholder="Tên nguồn (VD: Kho Đề Mở)"
              data-testid="crawler-new-name-input"
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            />
            <input
              type="text"
              value={newCrawlerDomain}
              onChange={(e) => setNewCrawlerDomain(e.target.value)}
              placeholder="Domain (VD: de.example.edu.vn)"
              data-testid="crawler-new-domain-input"
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            />
            <select
              value={newCrawlerAdapter}
              onChange={(e) => handleAdapterChange(e.target.value)}
              aria-label="Adapter bóc tách"
              data-testid="crawler-adapter-select"
              className="rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs font-semibold text-slate-700"
            >
              <option value="web_html_v1">web_html_v1 (Tổng quát)</option>
              {siteAdapters.map((adapter) => (
                <option key={adapter.adapter_key} value={adapter.adapter_key}>
                  {adapter.adapter_key} · {adapter.name} ({adapter.seed_count} seed)
                </option>
              ))}
            </select>
            <button
              type="submit"
              disabled={crawlRunning}
              data-testid="crawler-register-btn"
              className="rounded-lg border border-slate-400 bg-white px-3 py-1.5 text-xs font-bold text-slate-800 hover:bg-slate-100 disabled:opacity-50"
            >
              + Đăng ký nguồn
            </button>
          </form>

          <form onSubmit={handleRunCrawlerFetch} className="space-y-2 border-t border-slate-200 pt-3">
            {crawlerSources.length > 0 && (
              <div className="flex items-center gap-2">
                <select
                  value={crawlerSourceId}
                  onChange={(e) => setCrawlerSourceId(e.target.value)}
                  aria-label="Chọn nguồn Crawler đã đăng ký"
                  data-testid="crawler-source-select"
                  className="flex-1 rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-800"
                >
                  <option value="">-- Chọn nguồn từ CSDL ({crawlerSources.length}) --</option>
                  {crawlerSources.map((src) => (
                    <option key={src.id} value={src.id}>
                      {src.name} ({src.adapter_key ?? "web_html_v1"} · {src.policy_status} · {src.url_count ?? 0} URL)
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={loadingSources}
                  onClick={() => void loadCrawlerSources()}
                  className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[11px] font-bold text-slate-700 hover:bg-slate-100"
                >
                  {loadingSources ? "Đang tải..." : "Làm mới"}
                </button>
              </div>
            )}
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <input
                type="text"
                value={crawlerSourceId}
                onChange={(e) => setCrawlerSourceId(e.target.value)}
                placeholder="source_id (UUID)"
                data-testid="crawler-source-id-input"
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs sm:col-span-2"
              />
              <input
                type="number"
                min={1}
                max={100}
                value={crawlMaxQ}
                onChange={(e) => setCrawlMaxQ(Number(e.target.value) || 20)}
                aria-label="Số câu tối đa"
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div className="flex gap-2">
              <input
                type="url"
                value={crawlUrl}
                onChange={(e) => setCrawlUrl(e.target.value)}
                placeholder="https://..."
                data-testid="crawler-fetch-url-input"
                className="flex-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              />
              <button
                type="submit"
                disabled={crawlRunning}
                data-testid="crawler-fetch-import-btn"
                className="rounded-lg bg-indigo-700 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-indigo-800 disabled:opacity-50"
              >
                {crawlRunning ? "Đang quét..." : "Fetch & Import"}
              </button>
            </div>
            <div className="flex flex-wrap gap-2 pt-1">
              <button
                type="button"
                disabled={crawlRunning}
                onClick={() => void handleRunDiscoverListing()}
                data-testid="crawler-discover-btn"
                className="rounded-lg border border-indigo-300 bg-indigo-50 px-3 py-1.5 text-xs font-bold text-indigo-900 hover:bg-indigo-100 disabled:opacity-50"
              >
                Quét trang mục lục (`discover`)
              </button>
              <button
                type="button"
                disabled={crawlRunning}
                onClick={() => void handleRunSiteCrawl()}
                data-testid="crawler-site-crawl-btn"
                className="rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-bold text-emerald-900 hover:bg-emerald-100 disabled:opacity-50"
              >
                Chạy toàn bộ Seed Site (`site-crawl`)
              </button>
            </div>
          </form>

          {crawlResult && (
            <div
              data-testid="crawler-fetch-result"
              className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-950"
            >
              <strong>HTTP {crawlResult.http_status}</strong> · Tách được {crawlResult.extracted_count} câu ·{" "}
              Tạo mới: <strong>{crawlResult.created_count}</strong> · Trùng: {crawlResult.duplicate_count} · Trạng thái:{" "}
              <code>{crawlResult.source_policy_status}</code>
            </div>
          )}

          {discoverResult && (
            <div
              data-testid="crawler-discover-result"
              className="rounded-lg border border-indigo-200 bg-indigo-50 p-3 text-xs text-indigo-950"
            >
              <strong>Discover HTTP {discoverResult.http_status}:</strong> Tìm thấy {discoverResult.found} liên kết ·{" "}
              Đẩy vào hàng đợi: <strong>{discoverResult.queued_count}</strong> · Đã có sẵn: {discoverResult.already_known}
            </div>
          )}

          {siteCrawlResult && (
            <div
              data-testid="crawler-site-crawl-result"
              className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-950"
            >
              <strong>Đã kích hoạt Site Crawl:</strong> Đưa <strong>{siteCrawlResult.queued_count}</strong> trang seed vào hàng đợi Worker (`v113_crawl_loop`).
            </div>
          )}
        </div>

        {/* A03 Google Drive Auto-Ingest */}
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3">
          <h3 className="text-sm font-extrabold text-slate-900">2. A03 Google Drive Auto-Ingest</h3>

          <form onSubmit={handleConnectDrive} className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <input
              type="text"
              value={newDriveName}
              onChange={(e) => setNewDriveName(e.target.value)}
              placeholder="Tên kết nối Drive"
              data-testid="drive-new-name-input"
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            />
            <input
              type="text"
              value={newDriveVaultRef}
              onChange={(e) => setNewDriveVaultRef(e.target.value)}
              placeholder="vault://... hoặc env:VAR"
              data-testid="drive-vault-ref-input"
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs"
            />
            <button
              type="submit"
              disabled={driveRunning}
              data-testid="drive-connect-btn"
              className="rounded-lg border border-slate-400 bg-white px-3 py-1.5 text-xs font-bold text-slate-800 hover:bg-slate-100 disabled:opacity-50"
            >
              + Kết nối Drive
            </button>
          </form>

          <form onSubmit={handleRunDriveFetch} className="space-y-2 border-t border-slate-200 pt-3">
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <input
                type="text"
                value={driveConnId}
                onChange={(e) => setDriveConnId(e.target.value)}
                placeholder="connection_id (UUID)"
                data-testid="drive-conn-id-input"
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs sm:col-span-2"
              />
              <select
                value={driveMode}
                onChange={(e) => setDriveMode(e.target.value as "AUTO" | "QUESTIONS" | "DOCUMENTS")}
                data-testid="drive-mode-select"
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-semibold"
              >
                <option value="AUTO">AUTO</option>
                <option value="QUESTIONS">QUESTIONS</option>
                <option value="DOCUMENTS">DOCUMENTS</option>
              </select>
            </div>
            <div className="flex gap-2">
              <input
                type="text"
                value={driveFolderId}
                onChange={(e) => setDriveFolderId(e.target.value)}
                placeholder="Google Drive folder_id"
                data-testid="drive-folder-id-input"
                className="flex-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs"
              />
              <input
                type="number"
                min={1}
                max={50}
                value={driveMaxFiles}
                onChange={(e) => setDriveMaxFiles(Number(e.target.value) || 20)}
                aria-label="Số file tối đa"
                className="w-16 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
              />
              <button
                type="submit"
                disabled={driveRunning}
                data-testid="drive-fetch-import-btn"
                className="rounded-lg bg-blue-700 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-blue-800 disabled:opacity-50"
              >
                {driveRunning ? "Đang đồng bộ..." : "Sync Drive"}
              </button>
            </div>
          </form>

          {driveResult && (
            <div
              data-testid="drive-fetch-result"
              className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-950 space-y-1"
            >
              <div>
                Folder <code>{driveResult.folder_id}</code> · Tìm thấy {driveResult.listed} file · Câu hỏi tạo mới:{" "}
                <strong>{driveResult.created_question_count}</strong> · Tài liệu:{" "}
                <strong>{driveResult.content_item_count}</strong>
              </div>
              {driveResult.files.length > 0 && (
                <ul className="list-disc pl-4 text-[11px]">
                  {driveResult.files.map((f) => (
                    <li key={f.drive_file_id}>
                      {f.name} → <code>{f.kind}</code>
                      {f.reason ? ` (${f.reason})` : ` (${f.question_ids.length} câu)`}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
