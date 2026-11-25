"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { StudioHeader } from "@/components/studio/StudioHeader";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import {
  AUTH_CHANGED_EVENT,
  canAccessStudioBank,
  getAuthSession,
  hasAuthToken,
  isDemoModeClient,
  type AuthSession,
} from "@/lib/auth-client";
import {
  CONTENT_TYPE_LABELS,
  blockLabel,
  blockSolution,
  blockText,
  buildContentBankUrl,
  countsBySubtree,
  editedBlockPayload,
  levelLabel,
  statsRows,
  type ContentBankDetail,
  type ContentBankFilters,
  type ContentBankListItem,
  type ContentBankListResponse,
  type ContentBlockJson,
  type ContentTopicCount,
} from "@/lib/content-bank";
import {
  buildTaxonomyTree,
  getCascadingTaxonomySelection,
  getTaxonomyTrail,
  type TaxonomyNodeLike,
} from "@/lib/taxonomy-tree";
import type { UserTier } from "@/lib/ui-state-machine";
import { fetchAllTaxonomyNodes, shouldHydrateLive, workspaceCall } from "@/lib/workspace-api";

const ADMIN_ROLES = ["ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN"];
const EMPTY_FILTERS: ContentBankFilters = {
  q: "",
  contentType: "",
  publicationStatus: "",
  verificationStatus: "",
  taxonomyNodeId: "",
};

const PUBLICATION_CLASS: Readonly<Record<string, string>> = {
  PUBLISHED: "border-emerald-200 bg-emerald-100 text-emerald-900",
  DRAFT: "border-amber-200 bg-amber-100 text-amber-900",
  ARCHIVED: "border-slate-300 bg-slate-200 text-slate-700",
};

function axisClass(kind: "verification" | "rights" | "visibility", value: string): string {
  if (kind === "verification") {
    if (value === "VERIFIED") return "border-emerald-200 bg-emerald-50 text-emerald-800";
    if (value === "DISPUTED" || value === "REJECTED") return "border-rose-200 bg-rose-50 text-rose-800";
    return "border-slate-200 bg-slate-100 text-slate-700";
  }
  if (kind === "rights") {
    if (["OWNED", "LICENSED", "ALLOWED_DERIVATIVE"].includes(value)) {
      return "border-emerald-200 bg-emerald-50 text-emerald-800";
    }
    if (value === "PENDING_REVIEW") return "border-amber-200 bg-amber-50 text-amber-800";
    return "border-rose-200 bg-rose-50 text-rose-800";
  }
  return value === "SYSTEM_PUBLIC"
    ? "border-indigo-200 bg-indigo-50 text-indigo-800"
    : "border-slate-200 bg-slate-100 text-slate-700";
}

function AxesBadges({ item, testId }: { item: ContentBankListItem["item"]; testId?: string }) {
  const badge = "rounded-full border px-2 py-0.5 text-[10px] font-bold";
  return (
    <div data-testid={testId} className="flex flex-wrap items-center gap-1.5">
      <span className={`${badge} ${PUBLICATION_CLASS[item.publication_status] ?? "border-slate-200 bg-slate-100"}`}>
        XB: {item.publication_status}
      </span>
      <span className={`${badge} ${axisClass("verification", item.verification_status)}`}>
        TD: {item.verification_status}
      </span>
      <span className={`${badge} ${axisClass("rights", item.rights_status)}`}>BQ: {item.rights_status}</span>
      <span className={`${badge} ${axisClass("visibility", item.visibility_scope)}`}>PV: {item.visibility_scope}</span>
    </div>
  );
}

function Trail({ trail, testId }: { trail: readonly TaxonomyNodeLike[]; testId?: string }) {
  if (trail.length === 0) {
    return <p className="text-[11px] italic text-slate-400">Chưa gắn chủ đề</p>;
  }
  return (
    <p data-testid={testId} className="text-[11px] font-semibold text-emerald-700">
      {trail.map((n) => n.name).join(" › ")}
    </p>
  );
}

function distinctHeading(label: string, heading?: string): string {
  const raw = (heading ?? "").trim();
  if (!raw) return "";
  const norm = (s: string) =>
    s
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "");
  const nl = norm(label);
  const nh = norm(raw);
  if (!nh || nh === nl || nl.startsWith(nh) || nh.startsWith(nl)) return "";
  return raw;
}

function BlockView({ block, testId }: { block: ContentBlockJson; testId?: string }) {
  const meta = blockLabel(block.block_type);
  const rawHeading = typeof block.payload_json.heading === "string" ? block.payload_json.heading : "";
  const heading = distinctHeading(meta.label, rawHeading);
  const text = blockText(block.payload_json);
  const solution = blockSolution(block.payload_json);
  const isFormula = block.block_type === "FORMULA_BOX" && typeof block.payload_json.latex === "string";
  return (
    <article data-testid={testId} className={`rounded-xl border border-slate-200 border-l-4 p-3 ${meta.accent}`}>
      <div className="mb-1 flex flex-wrap items-baseline gap-2">
        <span className="text-[11px] font-extrabold uppercase tracking-wide">{meta.label}</span>
        {heading && <span className="text-xs font-semibold text-slate-600">{heading}</span>}
      </div>
      <div className="text-sm leading-relaxed text-slate-900">
        <QuestionContent
          text={text || "(trống)"}
          kind="explanation"
          pureFormula={isFormula}
          displayMode={isFormula}
        />
      </div>
      {solution && (
        <div
          data-testid={testId ? `${testId}-solution` : undefined}
          className="mt-2 rounded-lg border border-emerald-200 bg-white/80 p-2.5"
        >
          <div className="mb-1 text-[11px] font-extrabold uppercase tracking-wide text-emerald-800">Lời giải</div>
          <div className="text-sm leading-relaxed text-slate-900">
            <QuestionContent text={solution} kind="explanation" />
          </div>
        </div>
      )}
    </article>
  );
}

interface DraftEdit {
  readonly title: string;
  readonly texts: readonly string[];
  readonly solutions: readonly string[];
}

export interface ContentBankShellProps {
  initialItems?: readonly ContentBankListItem[];
  initialTaxonomy?: readonly TaxonomyNodeLike[];
  initialCounts?: readonly ContentTopicCount[];
  initialUserTier?: UserTier;
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function ContentBankShell({
  initialItems,
  initialTaxonomy,
  initialCounts,
  initialUserTier = "TEACHER_PRO",
  fetchFn,
  apiBase = "",
}: ContentBankShellProps) {
  const [userTier, setUserTier] = useState<UserTier>(initialUserTier);
  const [session, setSession] = useState<AuthSession | null>(null);
  const [hasToken, setHasToken] = useState(false);
  const [authChecked, setAuthChecked] = useState(false);

  const [taxonomyNodes, setTaxonomyNodes] = useState<readonly TaxonomyNodeLike[]>(() => initialTaxonomy ?? []);
  const [counts, setCounts] = useState<readonly ContentTopicCount[]>(() => initialCounts ?? []);
  const [items, setItems] = useState<readonly ContentBankListItem[]>(() => initialItems ?? []);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loadingList, setLoadingList] = useState(false);

  const [searchInput, setSearchInput] = useState("");
  const [filters, setFilters] = useState<ContentBankFilters>(EMPTY_FILTERS);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<ReadonlySet<string>>(() => new Set());
  const [detail, setDetail] = useState<ContentBankDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [edit, setEdit] = useState<DraftEdit | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [bulkProgress, setBulkProgress] = useState<{ current: number; total: number } | null>(null);
  const [bulkSummary, setBulkSummary] = useState<{
    readonly publish: boolean;
    readonly total: number;
    readonly succeeded: number;
    readonly failed: readonly string[];
  } | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [apiErrorStatus, setApiErrorStatus] = useState<number | null>(null);
  const inspectorRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    inspectorRef.current?.scrollTo?.({ top: 0 });
  }, [detail?.item.id]);

  const isAdmin = useMemo(
    () => (session?.roles ?? []).some((r) => ADMIN_ROLES.includes(r.toUpperCase())),
    [session],
  );
  const tree = useMemo(() => buildTaxonomyTree(taxonomyNodes), [taxonomyNodes]);
  const cascade = useMemo(
    () => getCascadingTaxonomySelection(filters.taxonomyNodeId, tree),
    [filters.taxonomyNodeId, tree],
  );
  const bySubtree = useMemo(
    () => countsBySubtree(counts, tree, filters.contentType),
    [counts, tree, filters.contentType],
  );
  const rows = useMemo(() => statsRows(tree, bySubtree, filters.taxonomyNodeId), [tree, bySubtree, filters]);
  const selectedTrail = useMemo(
    () => (filters.taxonomyNodeId ? getTaxonomyTrail(filters.taxonomyNodeId, tree) : []),
    [filters.taxonomyNodeId, tree],
  );
  const trailOf = useCallback(
    (nodeId: string | null) => (nodeId ? getTaxonomyTrail(nodeId, tree) : []),
    [tree],
  );

  const reportError = (res: { error: string; status: number }) => {
    setApiError(res.error);
    setApiErrorStatus(res.status);
  };

  useEffect(() => {
    const sync = () => {
      setSession(getAuthSession());
      setHasToken(hasAuthToken());
      setAuthChecked(true);
    };
    sync();
    window.addEventListener(AUTH_CHANGED_EVENT, sync);
    return () => window.removeEventListener(AUTH_CHANGED_EVENT, sync);
  }, []);

  const live = useCallback(
    (hasInitial: boolean) => shouldHydrateLive({ hasInitialData: hasInitial, apiBase }),
    [apiBase],
  );

  const loadTaxonomyAndCounts = useCallback(async () => {
    if (live(Boolean(initialTaxonomy))) {
      const res = await fetchAllTaxonomyNodes<TaxonomyNodeLike>({ fetchFn, apiBase, limit: 100 });
      if (res.ok && res.items.length > 0) setTaxonomyNodes(res.items);
    }
    if (live(Boolean(initialCounts))) {
      const res = await workspaceCall<ContentTopicCount[]>({
        url: "/api/v1/content/stats", method: "GET", fetchFn, apiBase, redirectOn401: false,
      });  // prettier-ignore
      if (res.ok && Array.isArray(res.data)) setCounts(res.data);
    }
  }, [apiBase, fetchFn, initialCounts, initialTaxonomy, live]);

  const loadItems = useCallback(
    async (cursor: string | null, append: boolean) => {
      if (!live(Boolean(initialItems))) return;
      setLoadingList(true);
      const res = await workspaceCall<ContentBankListResponse>({
        url: buildContentBankUrl(filters, cursor), method: "GET", fetchFn, apiBase, redirectOn401: false,
      });  // prettier-ignore
      setLoadingList(false);
      if (!res.ok) {
        reportError(res);
        return;
      }
      const incoming = res.data?.items ?? [];
      setItems((prev) => (append ? [...prev, ...incoming] : incoming));
      setNextCursor(res.data?.next_cursor ?? null);
      setHasMore(Boolean(res.data?.has_more));
    },
    [apiBase, fetchFn, filters, initialItems, live],
  );

  const forbidden = authChecked && hasToken && session !== null && !initialItems && !canAccessStudioBank(session);

  useEffect(() => {
    if (!authChecked || forbidden) return;
    void loadTaxonomyAndCounts();
  }, [authChecked, forbidden, loadTaxonomyAndCounts]);

  useEffect(() => {
    if (!authChecked || forbidden) return;
    void loadItems(null, false);
  }, [authChecked, forbidden, loadItems]);

  const startEdit = (d: ContentBankDetail) => {
    setEdit({
      title: d.shown_version.title,
      texts: d.shown_version.blocks.map((b) => blockText(b.payload_json)),
      solutions: d.shown_version.blocks.map((b) => blockSolution(b.payload_json)),
    });
  };

  const loadDetail = useCallback(
    async (contentId: string, versionId?: string) => {
      setSelectedId(contentId);
      setFeedback(null);
      setEdit(null);
      if (!live(false)) {
        const local = items.find((i) => i.item.id === contentId);
        if (local) {
          setDetail({
            item: local.item,
            taxonomy_code_path: local.taxonomy_code_path,
            shown_version: {
              id: local.version_id,
              content_item_id: local.item.id,
              version_no: local.version_no,
              title: local.title,
              summary_md: local.summary_md,
              blocks: local.blocks_preview.map((b) => ({
                block_order: b.block_order,
                block_type: b.block_type,
                payload_json: { heading: b.heading, text: b.text, solution_md: b.solution_md },
              })),
              status: local.status,
              is_immutable: local.is_immutable,
              created_at: local.item.created_at,
            },
            versions: [
              {
                id: local.version_id, version_no: local.version_no, title: local.title, status: local.status,
                is_immutable: local.is_immutable, created_at: local.item.created_at,
              },
            ],  // prettier-ignore
            can_edit: false,
          });
        }
        return;
      }
      setLoadingDetail(true);
      const query = versionId ? `?version_id=${encodeURIComponent(versionId)}` : "";
      const res = await workspaceCall<ContentBankDetail>({
        url: `/api/v1/content/${encodeURIComponent(contentId)}${query}`, method: "GET", fetchFn, apiBase,
        redirectOn401: false,
      });  // prettier-ignore
      setLoadingDetail(false);
      if (!res.ok) {
        reportError(res);
        return;
      }
      if (res.data) setDetail(res.data);
    },
    [apiBase, fetchFn, items, live],
  );

  const refreshAfter = async (message: string) => {
    if (selectedId) await loadDetail(selectedId); // clears the previous feedback: the new one is set after it
    await loadItems(null, false);
    await loadTaxonomyAndCounts();
    setFeedback(message);
  };

  const approve = async (publish: boolean) => {
    if (!detail) return;
    setBusy(publish ? "publish" : "approve");
    setApiError(null);
    const res = await workspaceCall<{ item: ContentBankListItem["item"] }>({
      url: `/api/v1/content/${detail.item.id}/approve-and-publish`, method: "POST", json: { publish }, fetchFn,
      apiBase, redirectOn401: false,
    });  // prettier-ignore
    setBusy(null);
    if (!res.ok) {
      reportError(res);
      return;
    }
    await refreshAfter(publish ? "Đã duyệt, mở quyền và xuất bản học liệu." : "Đã duyệt & mở quyền học liệu.");
  };

  const saveDraft = async () => {
    if (!detail || !edit) return;
    setBusy("save");
    setApiError(null);
    const blocks = detail.shown_version.blocks.map((b, i) => ({
      block_order: b.block_order,
      block_type: b.block_type,
      payload_json: editedBlockPayload(
        b,
        edit.texts[i] ?? "",
        b.block_type === "WORKED_EXAMPLE" ? (edit.solutions[i] ?? "") : undefined,
      ),
    }));
    const res = await workspaceCall({
      url: `/api/v1/content-versions/${detail.shown_version.id}`, method: "PATCH",
      json: { title: edit.title, blocks }, fetchFn, apiBase, redirectOn401: false,
    });  // prettier-ignore
    setBusy(null);
    if (!res.ok) {
      reportError(res);
      return;
    }
    await refreshAfter(`Đã lưu bản nháp v${detail.shown_version.version_no}.`);
  };

  const forkVersion = async () => {
    if (!detail) return;
    setBusy("fork");
    setApiError(null);
    const res = await workspaceCall<{ version_no: number }>({
      url: `/api/v1/content/${detail.item.id}/versions`, method: "POST", json: {}, fetchFn, apiBase,
      redirectOn401: false,
    });  // prettier-ignore
    setBusy(null);
    if (!res.ok) {
      reportError(res);
      return;
    }
    await refreshAfter(`Đã tạo phiên bản nháp mới v${res.data?.version_no ?? ""}.`);
  };

  const detailTrail = detail ? trailOf(detail.item.primary_taxonomy_node_id) : [];
  const lessonOfDetail = detailTrail.length >= 3 ? detailTrail[2] : undefined;
  const dangChoices = lessonOfDetail ? (tree.childrenByParentId.get(lessonOfDetail.id) ?? []) : [];

  const moveTopic = async (nodeId: string) => {
    const targetId = nodeId || lessonOfDetail?.id || "";
    if (!detail || !targetId) return;
    setBusy("topic");
    const res = await workspaceCall({
      url: `/api/v1/content/${detail.item.id}/topic`, method: "PATCH", json: { primary_taxonomy_node_id: targetId },
      fetchFn, apiBase, redirectOn401: false,
    });  // prettier-ignore
    setBusy(null);
    if (!res.ok) {
      reportError(res);
      return;
    }
    await refreshAfter("Đã đổi Dạng / chủ đề của học liệu.");
  };

  const toggleSelected = (contentId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(contentId)) next.delete(contentId);
      else next.add(contentId);
      return next;
    });
  };

  const selectableItems = useMemo(
    () => items.filter((e) => !session?.tenantId || e.item.tenant_id === session.tenantId),
    [items, session],
  );
  const allPageSelected =
    selectableItems.length > 0 && selectableItems.every((e) => selectedIds.has(e.item.id));

  const toggleSelectAll = () => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (allPageSelected) {
        for (const e of selectableItems) next.delete(e.item.id);
      } else {
        for (const e of selectableItems) next.add(e.item.id);
      }
      return next;
    });
  };

  const bulkApprove = async (publish: boolean) => {
    const targets = items.filter((e) => selectedIds.has(e.item.id));
    if (targets.length === 0 || busy !== null) return;
    setBusy(publish ? "bulk-publish" : "bulk-approve");
    setApiError(null);
    setBulkSummary(null);
    setBulkProgress({ current: 0, total: targets.length });
    const succeededIds: string[] = [];
    const failed: string[] = [];
    for (let i = 0; i < targets.length; i += 1) {
      const target = targets[i]!;
      setBulkProgress({ current: i + 1, total: targets.length });
      const res = await workspaceCall({
        url: `/api/v1/content/${target.item.id}/approve-and-publish`,
        method: "POST",
        json: { publish },
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      if (res.ok) succeededIds.push(target.item.id);
      else failed.push(`${target.item.slug}: ${res.error}`);
    }
    setBusy(null);
    setBulkProgress(null);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const id of succeededIds) next.delete(id);
      return next;
    });
    setBulkSummary({ publish, total: targets.length, succeeded: succeededIds.length, failed });
    await refreshAfter(
      publish
        ? `Đã duyệt & xuất bản ${succeededIds.length}/${targets.length} học liệu.`
        : `Đã duyệt & mở quyền ${succeededIds.length}/${targets.length} học liệu.`,
    );
  };

  const setTopic = (nodeId: string) => setFilters((f) => ({ ...f, taxonomyNodeId: nodeId }));
  const editable = Boolean(detail?.can_edit && !detail.shown_version.is_immutable);
  const selectClass =
    "w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs disabled:bg-slate-100 disabled:text-slate-400";

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <StudioHeader activeRoute="ws4-content" userTier={userTier} onTierChange={setUserTier} />
      <main data-testid="content-bank-layout" className="mx-auto max-w-[1600px] space-y-4 px-4 py-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-extrabold text-slate-900">Ngân hàng học liệu</h1>
            <p className="text-xs text-slate-500">
              Bài giảng, phương pháp giải theo Dạng và tài liệu chuyên đề của trường cùng học liệu hệ thống.
            </p>
          </div>
          <Link
            href="/hoc-lieu"
            className="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50"
          >
            Xem danh mục Học liệu
          </Link>
        </div>

        <WorkspaceApiAlert
          message={apiError}
          status={apiErrorStatus}
          onDismiss={() => {
            setApiError(null);
            setApiErrorStatus(null);
          }}
        />
        {feedback && (
          <div
            data-testid="content-bank-feedback"
            className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-semibold text-emerald-900"
          >
            {feedback}
          </div>
        )}

        {forbidden ? (
          <section
            data-testid="content-bank-forbidden"
            className="rounded-2xl border border-rose-200 bg-rose-50 p-5 text-sm text-rose-900"
          >
            Ngân hàng học liệu dành cho tác giả nội dung và quản trị viên.
          </section>
        ) : !hasToken && authChecked && !initialItems && !isDemoModeClient() ? (
          <section
            data-testid="content-bank-auth-prompt"
            className="rounded-2xl border border-amber-200 bg-amber-50/80 p-5 text-sm text-amber-950"
          >
            <p className="font-bold">Cần đăng nhập tài khoản tác giả / quản trị để xem Ngân hàng học liệu</p>
            <Link
              href="/dang-nhap"
              className="mt-3 inline-block rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-bold text-white hover:bg-amber-800"
            >
              Đi tới Đăng nhập
            </Link>
          </section>
        ) : (
          <>
            <section aria-label="Bộ lọc Ngân hàng học liệu" className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
              <form
                className="grid gap-3 md:grid-cols-6"
                onSubmit={(e) => {
                  e.preventDefault();
                  setFilters((f) => ({ ...f, q: searchInput }));
                }}
              >
                <div className="md:col-span-3">
                  <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                    Tìm tiêu đề, slug hoặc tóm tắt
                  </label>
                  <input
                    type="search"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    placeholder="VD: hypebol, phuong-phap-giai..."
                    data-testid="cb-search-input"
                    className="w-full rounded-xl border border-slate-300 px-3 py-2 text-xs focus:border-indigo-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                    Loại học liệu
                  </label>
                  <select
                    value={filters.contentType}
                    onChange={(e) => setFilters((f) => ({ ...f, contentType: e.target.value }))}
                    data-testid="cb-type-select"
                    className={selectClass}
                  >
                    <option value="">Tất cả</option>
                    <option value="LESSON">{CONTENT_TYPE_LABELS.LESSON}</option>
                    <option value="DOCUMENT">{CONTENT_TYPE_LABELS.DOCUMENT}</option>
                    <option value="ARTICLE">{CONTENT_TYPE_LABELS.ARTICLE}</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                    Xuất bản
                  </label>
                  <select
                    value={filters.publicationStatus}
                    onChange={(e) => setFilters((f) => ({ ...f, publicationStatus: e.target.value }))}
                    data-testid="cb-status-select"
                    className={selectClass}
                  >
                    <option value="">Tất cả (trừ lưu trữ)</option>
                    <option value="PUBLISHED">Đã xuất bản (PUBLISHED)</option>
                    <option value="DRAFT">Bản nháp (DRAFT)</option>
                    <option value="ARCHIVED">Lưu trữ (ARCHIVED)</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                    Kiểm định
                  </label>
                  <select
                    value={filters.verificationStatus}
                    onChange={(e) => setFilters((f) => ({ ...f, verificationStatus: e.target.value }))}
                    data-testid="cb-verification-select"
                    className={selectClass}
                  >
                    <option value="">Tất cả</option>
                    <option value="VERIFIED">Đã kiểm định (VERIFIED)</option>
                    <option value="UNCHECKED">Chưa kiểm tra (UNCHECKED)</option>
                    <option value="REJECTED">Từ chối (REJECTED)</option>
                  </select>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3 md:col-span-6">
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[11px] font-bold uppercase tracking-wide text-slate-700">
                      Chủ đề phân cấp (Môn/Khối → Chương → Bài → Dạng)
                    </span>
                    {filters.taxonomyNodeId && (
                      <button
                        type="button"
                        onClick={() => setTopic("")}
                        className="text-[11px] font-semibold text-indigo-700 hover:underline"
                      >
                        Bỏ lọc chủ đề
                      </button>
                    )}
                  </div>
                  <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                    <select
                      aria-label="Môn / Khối"
                      value={cascade.gradeId}
                      onChange={(e) => setTopic(e.target.value)}
                      data-testid="cb-taxonomy-subject-select"
                      className={selectClass}
                    >
                      <option value="">Tất cả môn / khối</option>
                      {tree.gradeRoots.map((n) => (
                        <option key={n.id} value={n.id}>
                          {n.name}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Chương"
                      value={cascade.chapterId}
                      disabled={cascade.chapterOptions.length === 0}
                      onChange={(e) => setTopic(e.target.value || cascade.gradeId)}
                      data-testid="cb-taxonomy-chapter-select"
                      className={selectClass}
                    >
                      <option value="">{cascade.gradeId ? "Tất cả chương" : "Chọn môn trước"}</option>
                      {cascade.chapterOptions.map((n) => (
                        <option key={n.id} value={n.id}>
                          {n.name}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Bài"
                      value={cascade.lessonId}
                      disabled={cascade.lessonOptions.length === 0}
                      onChange={(e) => setTopic(e.target.value || cascade.chapterId)}
                      data-testid="cb-taxonomy-lesson-select"
                      className={selectClass}
                    >
                      <option value="">{cascade.chapterId ? "Tất cả bài" : "Chọn chương trước"}</option>
                      {cascade.lessonOptions.map((n) => (
                        <option key={n.id} value={n.id}>
                          {n.name}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Dạng"
                      value={cascade.skillId}
                      disabled={cascade.skillOptions.length === 0}
                      onChange={(e) => setTopic(e.target.value || cascade.lessonId)}
                      data-testid="cb-taxonomy-skill-select"
                      className={selectClass}
                    >
                      <option value="">
                        {cascade.lessonId
                          ? cascade.skillOptions.length > 0
                            ? "Tất cả dạng"
                            : "Theo bài (chưa tách dạng)"
                          : "Chọn bài trước"}
                      </option>
                      {cascade.skillOptions.map((n) => (
                        <option key={n.id} value={n.id}>
                          {n.name}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 md:col-span-6">
                  <button
                    type="submit"
                    data-testid="cb-apply-filter-btn"
                    className="rounded-xl bg-indigo-700 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-indigo-800"
                  >
                    Áp dụng lọc
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setSearchInput("");
                      setFilters(EMPTY_FILTERS);
                    }}
                    className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    Xóa bộ lọc
                  </button>
                </div>
              </form>
            </section>

            <section
              aria-label="Thống kê học liệu theo chủ đề"
              data-testid="cb-stats-table"
              className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
            >
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-extrabold text-slate-900">
                  Thống kê theo {levelLabel(selectedTrail.length)}
                  {selectedTrail.length > 0 && (
                    <span className="ml-2 text-xs font-semibold text-emerald-700">
                      {selectedTrail.map((n) => n.name).join(" › ")}
                    </span>
                  )}
                </h2>
                <span className="text-xs text-slate-500">
                  Tổng: {filters.taxonomyNodeId ? (bySubtree.get(filters.taxonomyNodeId) ?? 0) : counts.reduce(
                    (sum, c) => sum + (filters.contentType && c.content_type !== filters.contentType ? 0 : c.available), 0,
                  )}{" "}
                  học liệu
                </span>
              </div>
              {rows.length === 0 ? (
                <p className="text-xs italic text-slate-500">Không có mục con ở cấp này.</p>
              ) : (
                <table className="w-full text-left text-xs">
                  <thead className="text-[11px] uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="py-1.5">{levelLabel(selectedTrail.length)}</th>
                      <th className="py-1.5 text-right">Số học liệu</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr
                        key={row.node.id}
                        data-testid={`cb-stats-row-${row.node.id}`}
                        onClick={() => setTopic(row.node.id)}
                        className="cursor-pointer border-t border-slate-100 hover:bg-indigo-50/60"
                      >
                        <td className="py-1.5 font-semibold text-slate-800">{row.node.name}</td>
                        <td className="py-1.5 text-right font-bold text-slate-900">{row.count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>

            <div className="grid gap-5 lg:grid-cols-12">
              <section className="space-y-3 lg:col-span-7" aria-label="Danh sách học liệu">
                {isAdmin && selectableItems.length > 0 && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs">
                    <label className="flex cursor-pointer items-center gap-2 font-semibold text-slate-700">
                      <input
                        type="checkbox"
                        checked={allPageSelected}
                        onChange={toggleSelectAll}
                        data-testid="cb-select-all-checkbox"
                        className="h-4 w-4 rounded border-slate-300 text-indigo-700"
                      />
                      Chọn tất cả trang này ({selectableItems.length})
                    </label>
                    {selectedIds.size > 0 && (
                      <div data-testid="cb-bulk-bar" className="flex flex-wrap items-center gap-2">
                        <span className="font-bold text-indigo-800">
                          Đã chọn {selectedIds.size}
                          {bulkProgress ? ` (${bulkProgress.current}/${bulkProgress.total})` : ""}
                        </span>
                        <button
                          type="button"
                          data-testid="cb-bulk-approve-btn"
                          disabled={busy !== null}
                          onClick={() => void bulkApprove(false)}
                          className="rounded-lg bg-sky-700 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-sky-800 disabled:opacity-50"
                        >
                          Duyệt &amp; Mở quyền ({selectedIds.size})
                        </button>
                        <button
                          type="button"
                          data-testid="cb-bulk-publish-btn"
                          disabled={busy !== null}
                          onClick={() => void bulkApprove(true)}
                          className="rounded-lg bg-emerald-700 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-emerald-800 disabled:opacity-50"
                        >
                          Xuất bản hàng loạt ({selectedIds.size})
                        </button>
                        <button
                          type="button"
                          onClick={() => setSelectedIds(new Set())}
                          disabled={busy !== null}
                          className="rounded-lg border border-slate-300 px-2 py-1 text-[11px] font-semibold text-slate-600 hover:bg-slate-50"
                        >
                          Bỏ chọn
                        </button>
                      </div>
                    )}
                  </div>
                )}
                {bulkSummary && (
                  <div
                    data-testid="cb-bulk-summary"
                    className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 text-xs text-slate-800"
                  >
                    <p className="font-bold">
                      Kết quả {bulkSummary.publish ? "xuất bản" : "duyệt"} hàng loạt: {bulkSummary.succeeded}/
                      {bulkSummary.total} thành công
                    </p>
                    {bulkSummary.failed.length > 0 && (
                      <ul className="mt-1 list-disc pl-4 text-rose-700">
                        {bulkSummary.failed.map((f, idx) => (
                          <li key={idx}>{f}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
                {loadingList && items.length === 0 && <p className="text-xs text-slate-500">Đang tải học liệu…</p>}
                {!loadingList && items.length === 0 && (
                  <p data-testid="cb-empty" className="rounded-2xl border border-dashed border-slate-300 bg-white p-6 text-center text-sm text-slate-500">
                    Chưa có học liệu nào khớp bộ lọc.
                  </p>
                )}
                {items.map((entry) => {
                  const active = entry.item.id === selectedId;
                  const canSelect = isAdmin && (!session?.tenantId || entry.item.tenant_id === session.tenantId);
                  const checked = selectedIds.has(entry.item.id);
                  return (
                    <div
                      key={entry.item.id}
                      className={`flex items-start gap-2.5 rounded-2xl border bg-white p-4 shadow-xs transition ${
                        active ? "border-indigo-500 ring-2 ring-indigo-200" : "border-slate-200 hover:border-indigo-300"
                      }`}
                    >
                      {canSelect && (
                        <input
                          type="checkbox"
                          aria-label={`Chọn ${entry.title}`}
                          data-testid={`cb-select-${entry.item.id}`}
                          checked={checked}
                          onChange={() => toggleSelected(entry.item.id)}
                          className="mt-1 h-4 w-4 shrink-0 rounded border-slate-300 text-indigo-700"
                        />
                      )}
                      <button
                        type="button"
                        data-testid={`cb-card-${entry.item.id}`}
                        onClick={() => void loadDetail(entry.item.id)}
                        className="min-w-0 flex-1 text-left"
                      >
                        <div className="mb-1.5 flex flex-wrap items-center gap-2 text-[11px]">
                          <span className="font-mono font-bold text-slate-700">{entry.item.slug}</span>
                          <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-bold text-indigo-800">
                            {CONTENT_TYPE_LABELS[entry.item.content_type] ?? entry.item.content_type}
                          </span>
                          <span className="rounded-full bg-slate-100 px-2 py-0.5 font-bold text-slate-700">
                            v{entry.version_no}
                          </span>
                          <span className="text-slate-500">{entry.block_count} khối</span>
                        </div>
                        <Trail trail={trailOf(entry.item.primary_taxonomy_node_id)} testId={`cb-card-trail-${entry.item.id}`} />
                        <div className="my-1.5">
                          <AxesBadges item={entry.item} />
                        </div>
                        <h3 className="text-sm font-extrabold text-slate-900">{entry.title}</h3>
                        <div className="mt-2 space-y-1.5">
                          {entry.blocks_preview.map((b) => {
                            const label = blockLabel(b.block_type).label;
                            const heading = distinctHeading(label, b.heading);
                            return (
                              <div key={b.block_order} className="text-xs text-slate-700">
                                <div className="font-bold text-slate-500">
                                  {label}
                                  {heading ? ` (${heading})` : ""}:
                                </div>
                                <QuestionContent
                                  text={b.text ?? ""}
                                  kind="explanation"
                                  pureFormula={b.block_type === "FORMULA_BOX"}
                                />
                                {b.solution_md && (
                                  <div className="mt-0.5 border-l-2 border-emerald-300 pl-2 text-[11px] text-emerald-900">
                                    <span className="font-bold">Lời giải: </span>
                                    <QuestionContent text={b.solution_md} kind="explanation" />
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </button>
                    </div>
                  );
                })}
                {hasMore && (
                  <button
                    type="button"
                    data-testid="cb-load-more-btn"
                    disabled={loadingList}
                    onClick={() => void loadItems(nextCursor, true)}
                    className="w-full rounded-xl border border-slate-300 bg-white py-2 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    {loadingList ? "Đang tải…" : "Tải thêm học liệu"}
                  </button>
                )}
              </section>

              <aside className="lg:col-span-5" aria-label="Chi tiết & Biên tập học liệu">
                {!detail ? (
                  <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-6 text-center text-sm text-slate-500">
                    {loadingDetail ? "Đang tải chi tiết…" : "Chọn một học liệu để xem chi tiết và biên tập."}
                  </div>
                ) : (
                  <div
                    ref={inspectorRef}
                    data-testid="cb-inspector"
                    className="lg:sticky lg:top-36 lg:max-h-[calc(100vh-9.5rem)] lg:overflow-y-auto space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
                  >
                    <div>
                      <p className="font-mono text-xs font-bold text-slate-800">{detail.item.slug}</p>
                      <p className="font-mono text-[10px] text-slate-400">{detail.item.id}</p>
                    </div>
                    <AxesBadges item={detail.item} testId="cb-inspector-badges" />
                    <div className="flex flex-wrap gap-2">
                      {isAdmin && detail.can_edit && (
                        <>
                          <button
                            type="button"
                            data-testid="cb-approve-btn"
                            disabled={busy !== null || detail.item.verification_status === "VERIFIED"}
                            onClick={() => void approve(false)}
                            className="rounded-xl bg-sky-700 px-3 py-1.5 text-xs font-bold text-white hover:bg-sky-800 disabled:opacity-50"
                          >
                            {busy === "approve" ? "Đang duyệt…" : "Duyệt & Mở quyền"}
                          </button>
                          <button
                            type="button"
                            data-testid="cb-publish-btn"
                            disabled={busy !== null || (detail.item.publication_status === "PUBLISHED" && detail.shown_version.is_immutable)}
                            onClick={() => void approve(true)}
                            className="rounded-xl bg-emerald-700 px-3 py-1.5 text-xs font-bold text-white hover:bg-emerald-800 disabled:opacity-50"
                          >
                            {busy === "publish" ? "Đang xuất bản…" : "Xuất bản (Publish)"}
                          </button>
                        </>
                      )}
                      <Link
                        href={`/studio/content/${detail.item.id}`}
                        data-testid="cb-open-studio-link"
                        className="rounded-xl border border-indigo-300 px-3 py-1.5 text-xs font-bold text-indigo-800 hover:bg-indigo-50"
                      >
                        Mở trong Block Studio
                      </Link>
                      <Link
                        href={`/hoc-lieu/${detail.item.slug}`}
                        data-testid="cb-student-view-link"
                        className="rounded-xl border border-slate-300 px-3 py-1.5 text-xs font-bold text-slate-700 hover:bg-slate-50"
                      >
                        Xem trang Học sinh
                      </Link>
                    </div>

                    <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-2.5">
                      <p className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-600">Chủ đề / Chương / Bài / Dạng</p>
                      <Trail trail={detailTrail} testId="cb-inspector-trail" />
                      {detail.can_edit && dangChoices.length > 0 && (
                        <select
                          aria-label="Đổi Dạng"
                          data-testid="cb-move-dang-select"
                          value={detailTrail[3]?.id ?? ""}
                          disabled={busy !== null}
                          onChange={(e) => void moveTopic(e.target.value)}
                          className={`mt-2 ${selectClass}`}
                        >
                          <option value="">Theo bài (chưa gắn Dạng)</option>
                          {dangChoices.map((n) => (
                            <option key={n.id} value={n.id}>
                              {n.name}
                            </option>
                          ))}
                        </select>
                      )}
                    </div>

                    <div>
                      <p className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-600">Lịch sử phiên bản</p>
                      <div className="flex flex-wrap gap-1.5">
                        {detail.versions.map((v) => (
                          <button
                            key={v.id}
                            type="button"
                            data-testid={`cb-version-${v.version_no}`}
                            onClick={() => void loadDetail(detail.item.id, v.id)}
                            className={`rounded-lg border px-2 py-1 text-[11px] font-bold ${
                              v.id === detail.shown_version.id
                                ? "border-indigo-500 bg-indigo-50 text-indigo-800"
                                : "border-slate-200 text-slate-600 hover:bg-slate-50"
                            }`}
                          >
                            v{v.version_no} · {v.is_immutable ? "Đã khóa" : "Nháp"}
                          </button>
                        ))}
                      </div>
                    </div>

                    {editable && edit ? (
                      <div data-testid="cb-edit-form" className="space-y-2">
                        <input
                          aria-label="Tiêu đề"
                          value={edit.title}
                          onChange={(e) => setEdit({ ...edit, title: e.target.value })}
                          className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm font-bold"
                        />
                        {detail.shown_version.blocks.map((b, i) => (
                          <div key={b.block_order} className="space-y-1">
                            <label className="text-[11px] font-bold uppercase text-slate-500">
                              {blockLabel(b.block_type).label}
                            </label>
                            <textarea
                              aria-label={`Nội dung khối ${i + 1}`}
                              value={edit.texts[i] ?? ""}
                              onChange={(e) =>
                                setEdit({ ...edit, texts: edit.texts.map((t, j) => (j === i ? e.target.value : t)) })
                              }
                              rows={3}
                              className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 font-mono text-xs"
                            />
                            {b.block_type === "WORKED_EXAMPLE" && (
                              <textarea
                                aria-label={`Lời giải khối ${i + 1}`}
                                value={edit.solutions[i] ?? ""}
                                onChange={(e) =>
                                  setEdit({
                                    ...edit,
                                    solutions: edit.solutions.map((t, j) => (j === i ? e.target.value : t)),
                                  })
                                }
                                rows={3}
                                placeholder="Lời giải"
                                className="w-full rounded-lg border border-emerald-300 px-2.5 py-1.5 font-mono text-xs"
                              />
                            )}
                          </div>
                        ))}
                        <div className="flex gap-2">
                          <button
                            type="button"
                            data-testid="cb-save-draft-btn"
                            disabled={busy !== null}
                            onClick={() => void saveDraft()}
                            className="rounded-xl bg-indigo-700 px-3 py-1.5 text-xs font-bold text-white hover:bg-indigo-800 disabled:opacity-50"
                          >
                            {busy === "save" ? "Đang lưu…" : "Lưu bản nháp"}
                          </button>
                          <button
                            type="button"
                            onClick={() => setEdit(null)}
                            className="rounded-xl border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700"
                          >
                            Hủy
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h3 className="text-sm font-extrabold text-slate-900">{detail.shown_version.title}</h3>
                          {editable && (
                            <button
                              type="button"
                              data-testid="cb-edit-btn"
                              onClick={() => startEdit(detail)}
                              className="rounded-lg border border-indigo-300 px-2.5 py-1 text-[11px] font-bold text-indigo-800 hover:bg-indigo-50"
                            >
                              Sửa nhanh bản nháp
                            </button>
                          )}
                          {detail.can_edit && detail.shown_version.is_immutable && (
                            <button
                              type="button"
                              data-testid="cb-fork-btn"
                              disabled={busy !== null || detail.versions.some((v) => !v.is_immutable)}
                              onClick={() => void forkVersion()}
                              className="rounded-lg border border-amber-300 px-2.5 py-1 text-[11px] font-bold text-amber-900 hover:bg-amber-50 disabled:opacity-50"
                            >
                              {busy === "fork" ? "Đang tạo…" : "Tạo phiên bản nháp mới (Fork Version)"}
                            </button>
                          )}
                        </div>
                        {detail.shown_version.blocks.map((b) => (
                          <BlockView key={b.block_order} block={b} testId={`cb-block-${b.block_order}`} />
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </aside>
            </div>
          </>
        )}
      </main>
    </div>
  );
}
