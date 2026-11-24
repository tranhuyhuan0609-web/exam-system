"use client";

import React, { useEffect, useMemo, useState } from "react";
import { StudioHeader } from "@/components/studio/StudioHeader";
import { SafeKatexText } from "@/components/workspace/SafeKatexText";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import {
  EmptyState,
  ErrorBoundary,
  LoadingSkeleton,
  LockedProPreview,
  OfflineRetryBanner,
  SequenceConflictModal,
} from "@/components/workspace/WorkspaceStateViews";
import {
  lintStudioDocument,
  type ClientAssetPermissionEntry,
  type StudioBlockInput,
} from "@/lib/block-studio-linter";
import { toStudioBlock, type ContentBankDetail } from "@/lib/content-bank";
import { resolveWorkspaceUiState, type UserTier, type WorkspaceUiInput } from "@/lib/ui-state-machine";
import { shouldSyncLiveEntity, workspaceCall } from "@/lib/workspace-api";
import { StudioBlockEditor } from "./StudioBlockEditor";
import {
  BLOCK_TYPE_META,
  createDefaultStudioAssetCatalog,
  createDemoStudioContentDocument,
  type StudioContentDocumentData,
} from "./types";

export interface StudioContentEditorShellProps {
  contentId: string;
  initialDocument?: StudioContentDocumentData;
  assetCatalog?: ReadonlyMap<string, ClientAssetPermissionEntry>;
  initialUserTier?: UserTier;
  initialUiOverrides?: Partial<WorkspaceUiInput>;
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function StudioContentEditorShell({
  contentId,
  initialDocument,
  assetCatalog,
  initialUserTier = "TEACHER_PRO",
  initialUiOverrides,
  fetchFn,
  apiBase = "",
}: StudioContentEditorShellProps) {
  const [userTier, setUserTier] = useState<UserTier>(initialUserTier);
  const [doc, setDoc] = useState<StudioContentDocumentData>(
    () => initialDocument ?? createDemoStudioContentDocument(contentId),
  );
  const [previewViewport, setPreviewViewport] = useState<"DESKTOP" | "MOBILE">("DESKTOP");
  const [saveFeedback, setSaveFeedback] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [apiErrorStatus, setApiErrorStatus] = useState<number | null>(null);
  const [conflictDismissed, setConflictDismissed] = useState(false);
  const [loadingLive, setLoadingLive] = useState(false);

  // Opened from the content bank (a real item id): its newest version's blocks, not the demo document.
  useEffect(() => {
    if (initialDocument || !shouldSyncLiveEntity({ fetchFn, apiBase, entityIds: [contentId] })) return;
    let cancelled = false;
    setLoadingLive(true);
    void workspaceCall<ContentBankDetail>({
      url: `/api/v1/content/${encodeURIComponent(contentId)}`,
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => {
      if (cancelled) return;
      setLoadingLive(false);
      if (!res.ok) {
        setApiError(res.error);
        setApiErrorStatus(res.status);
        return;
      }
      const detail = res.data;
      if (!detail) return;
      const kind = detail.item.content_type;
      setDoc({
        contentId: detail.item.id,
        title: detail.shown_version.title,
        contentType: kind === "LESSON" || kind === "DOCUMENT" ? kind : "ARTICLE",
        authorTenantId: detail.item.tenant_id,
        requiresProAsset: detail.item.access_tier !== "FREE",
        previewPdfUrl: null,
        rawAssetUrl: null,
        blocks: detail.shown_version.blocks.map(toStudioBlock),
      });
    });
    return () => {
      cancelled = true;
    };
  }, [apiBase, contentId, fetchFn, initialDocument]);

  const catalog = useMemo(() => assetCatalog ?? createDefaultStudioAssetCatalog(), [assetCatalog]);

  const lintReport = useMemo(
    () =>
      lintStudioDocument(doc.blocks, {
        authorTenantId: doc.authorTenantId,
        assetCatalog: catalog,
      }),
    [doc.blocks, doc.authorTenantId, catalog],
  );

  const uiResolution = useMemo(
    () =>
      resolveWorkspaceUiState({
        isLoading: loadingLive,
        itemCount: doc.blocks.length,
        requiresProAsset: doc.requiresProAsset,
        userTier,
        previewPdfUrl: doc.previewPdfUrl,
        rawAssetUrl: doc.rawAssetUrl,
        ...initialUiOverrides,
        ...(conflictDismissed ? { isSequenceConflict409: false } : {}),
      }),
    [doc, userTier, initialUiOverrides, conflictDismissed, loadingLive],
  );

  const handleBlocksChange = (nextBlocks: StudioBlockInput[]) => {
    setDoc((prev) => ({ ...prev, blocks: nextBlocks }));
    setSaveFeedback(null);
  };

  const handleSaveDraft = async () => {
    if (!lintReport.valid) return;
    setApiError(null);
    setApiErrorStatus(null);
    if (!shouldSyncLiveEntity({ fetchFn, apiBase, entityIds: [doc.contentId] })) {
      setSaveFeedback(
        `Đã kiểm tra Pre-Submit Validator (0 lỗi) và lưu bản nháp demo '${doc.contentId}' (cục bộ).`,
      );
      return;
    }
    const result = await workspaceCall({
      url: `/api/v1/content/${encodeURIComponent(doc.contentId)}/drafts`,
      method: "POST",
      // the authoring API's shape: B01 blocks (the editor's markdown is the block text)
      json: {
        blocks: doc.blocks.map((b) => ({
          block_order: b.blockOrder,
          block_type: b.blockType,
          payload_json: { text: b.markdown ?? "", ...(b.assetIds?.length ? { asset_ids: b.assetIds } : {}) },
        })),
      },
      fetchFn,
      apiBase,
    });
    if (!result.ok) {
      setApiError(result.error);
      setApiErrorStatus(result.status);
      setSaveFeedback(null);
      return;
    }
    setSaveFeedback(`Đã kiểm tra Pre-Submit Validator (0 lỗi) và lưu bản nháp bài '${doc.contentId}'.`);
  };

  return (
    <ErrorBoundary
      errorCode={
        uiResolution.kind === "ErrorBoundary"
          ? (initialUiOverrides?.fatalErrorCode ?? "STUDIO_CONTENT_ERROR")
          : null
      }
    >
      <div className="min-h-screen bg-slate-50 text-slate-900">
        <StudioHeader activeRoute="ws4-content" userTier={userTier} onTierChange={setUserTier} />

        {uiResolution.kind === "SequenceConflictModal" && (
          <SequenceConflictModal
            conflict={{
              questionVersionId: contentId,
              questionLabel: doc.title,
              localPayload: { blockCount: doc.blocks.length },
              serverPayload: { revision: "newer" },
            }}
            onResolve={() => setConflictDismissed(true)}
          />
        )}

        {uiResolution.kind === "OfflineRetryBanner" && (
          <OfflineRetryBanner
            pendingCount={initialUiOverrides?.pendingAutosaveCount ?? 0}
            message={uiResolution.bannerMessage}
          />
        )}

        {uiResolution.kind === "LoadingSkeleton" ? (
          <LoadingSkeleton title="Đang tải VietJack Block Studio..." />
        ) : uiResolution.kind === "ErrorBoundary" ? (
          <ErrorBoundary
            errorCode={initialUiOverrides?.fatalErrorCode ?? "STUDIO_CONTENT_ERROR"}
            errorMessage={uiResolution.bannerMessage}
          />
        ) : uiResolution.kind === "LockedProPreview" ? (
          <main data-testid="ws4-locked-pro-container" className="mx-auto max-w-4xl px-4 py-8">
            <LockedProPreview
              title={`Học liệu bản quyền giới hạn: ${doc.title}`}
              userTier={userTier}
              requiresProAsset={doc.requiresProAsset}
              previewPdfUrl={uiResolution.exposedAssetUrl}
              rawAssetUrl={null}
              onUpgradeClick={() => setUserTier("TEACHER_PRO")}
            />
          </main>
        ) : uiResolution.kind === "EmptyState" ? (
          <EmptyState
            title="Bài học chưa có khối nội dung nào"
            description="Hãy thêm khối bằng lệnh /tomtat, /congthuc, /phuongphap, /chuy hoặc /vidu."
          />
        ) : (
          <main data-testid="ws4-content-studio-layout" className="mx-auto max-w-[1600px] px-4 py-5">
            {apiError && (
              <div className="mb-4">
                <WorkspaceApiAlert
                  message={apiError}
                  status={apiErrorStatus}
                  onDismiss={() => setApiError(null)}
                />
              </div>
            )}
            {/* Title & Validator Action Header */}
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
              <div className="flex-1">
                <label htmlFor="ws4-doc-title" className="text-[11px] font-bold uppercase text-slate-500">
                  Tiêu đề bài học ({doc.contentType})
                </label>
                <input
                  id="ws4-doc-title"
                  data-testid="ws4-doc-title-input"
                  type="text"
                  value={doc.title}
                  onChange={(e) => setDoc((prev) => ({ ...prev, title: e.target.value }))}
                  className="mt-0.5 w-full rounded-lg border border-slate-200 px-2.5 py-1 text-base font-extrabold text-slate-900 focus:border-indigo-500 focus:outline-none"
                />
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  data-testid="ws4-save-draft-btn"
                  disabled={!lintReport.valid}
                  onClick={() => void handleSaveDraft()}
                  className="rounded-lg bg-indigo-700 px-4 py-2 text-xs font-bold text-white transition hover:bg-indigo-800 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-600"
                >
                  Lưu bản nháp &amp; Gửi duyệt
                </button>
              </div>
            </div>

            {saveFeedback && (
              <div
                data-testid="ws4-save-feedback"
                className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-semibold text-emerald-900"
              >
                {saveFeedback}
              </div>
            )}

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
              {/* Left Column: Block Studio Editor */}
              <StudioBlockEditor
                blocks={doc.blocks}
                onChangeBlocks={handleBlocksChange}
                availableAssetIds={[...catalog.keys()]}
              />

              {/* Right Column: Live KaTeX Student Preview + Pre-Submit Validator */}
              <section className="flex flex-col gap-4">
                {/* Pre-Submit Validator Panel */}
                <div
                  data-testid="ws4-validator-panel"
                  className={`rounded-2xl border p-4 shadow-xs ${
                    lintReport.valid ? "border-emerald-200 bg-emerald-50/70" : "border-red-300 bg-red-50"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <h2 className="text-sm font-extrabold text-slate-900">
                      Pre-Submit Validator (KaTeX, XSS URL &amp; Asset ACL)
                    </h2>
                    <span
                      data-testid="ws4-validator-status"
                      className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${
                        lintReport.valid ? "bg-emerald-700 text-white" : "bg-red-700 text-white"
                      }`}
                    >
                      {lintReport.valid ? "HỢP LỆ (0 LỖI)" : `CHẶN LƯU (${lintReport.issues.length} LỖI)`}
                    </span>
                  </div>

                  {!lintReport.valid && (
                    <ul data-testid="ws4-validator-issues" className="mt-2.5 space-y-1.5 text-xs text-red-900">
                      {lintReport.issues.map((issue, idx) => (
                        <li
                          key={`${issue.code}-${issue.blockOrder}-${idx}`}
                          data-testid={`ws4-issue-${issue.code}`}
                          className="rounded-lg border border-red-200 bg-white px-3 py-1.5"
                        >
                          <span className="font-mono font-bold text-red-700">
                            [Khối #{issue.blockOrder} · {issue.code}]
                          </span>{" "}
                          {issue.message}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                {/* Live Student View Preview */}
                <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                    <div>
                      <h2 className="text-sm font-extrabold uppercase tracking-wide text-slate-800">
                        Live KaTeX Preview (Giao diện Học sinh)
                      </h2>
                      <p className="text-[11px] text-slate-500">
                        Dùng SafeKatexText (`throwOnError: false`, `trust: false`)
                      </p>
                    </div>
                    <div className="flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 p-1">
                      <button
                        type="button"
                        data-testid="ws4-viewport-desktop"
                        onClick={() => setPreviewViewport("DESKTOP")}
                        className={`rounded-md px-2.5 py-1 text-xs font-semibold ${
                          previewViewport === "DESKTOP" ? "bg-white text-indigo-700 shadow-xs" : "text-slate-600"
                        }`}
                      >
                        Desktop
                      </button>
                      <button
                        type="button"
                        data-testid="ws4-viewport-mobile"
                        onClick={() => setPreviewViewport("MOBILE")}
                        className={`rounded-md px-2.5 py-1 text-xs font-semibold ${
                          previewViewport === "MOBILE" ? "bg-white text-indigo-700 shadow-xs" : "text-slate-600"
                        }`}
                      >
                        Mobile
                      </button>
                    </div>
                  </div>

                  <div
                    data-testid="ws4-preview-viewport"
                    data-viewport-mode={previewViewport}
                    className={
                      previewViewport === "MOBILE"
                        ? "mx-auto max-w-[390px] space-y-3 rounded-2xl border-2 border-slate-300 bg-slate-50 p-4"
                        : "space-y-3"
                    }
                  >
                    {doc.blocks.map((block) => {
                      const meta = BLOCK_TYPE_META[block.blockType];
                      const isFormula = block.blockType === "FORMULA_BOX";
                      return (
                        <article
                          key={block.blockOrder}
                          data-testid={`ws4-preview-block-${block.blockType}`}
                          className={`rounded-xl border border-slate-200 border-l-4 p-4 ${meta.accent}`}
                        >
                          <div className="mb-1.5 text-xs font-extrabold uppercase tracking-wide text-slate-700">
                            {meta.title}
                          </div>
                          <div className="text-sm leading-relaxed text-slate-900">
                            <SafeKatexText
                              text={block.markdown ?? ""}
                              pureFormula={isFormula}
                              displayMode={isFormula}
                            />
                          </div>
                        </article>
                      );
                    })}
                  </div>
                </div>
              </section>
            </div>
          </main>
        )}
      </div>
    </ErrorBoundary>
  );
}
