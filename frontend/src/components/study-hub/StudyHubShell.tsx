"use client";

import React, { useEffect, useMemo, useState } from "react";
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
import type { LessonNeighbors, LessonPracticeQuestion } from "@/lib/public-seo-links";
import { resolveWorkspaceUiState, type UserTier, type WorkspaceUiInput } from "@/lib/ui-state-machine";
import { shouldHydrateLive, workspaceCall } from "@/lib/workspace-api";
import { AiTutorErrorDrawer } from "./AiTutorErrorDrawer";
import { ContentPreviewPdfButton } from "./ContentPreviewPdfButton";
import { CurriculumTreeSidebar } from "./CurriculumTreeSidebar";
import { H2EduHeader } from "./H2EduHeader";
import { LessonPracticeColumn } from "./LessonPracticeColumn";
import {
  createDemoStudyDocument,
  type CurriculumTreeNode,
  type StudyBlock,
  type StudyBlockKind,
  type StudyDocumentPayload,
  type StudyHubErrorNoteItem,
  type StudyPracticeItem,
} from "./types";

const STUDY_BLOCK_KINDS = new Set<StudyBlockKind>([
  "THEORY_SUMMARY",
  "FORMULA_BOX",
  "METHOD_STEPS",
  "TIP_WARNING",
  "WORKED_EXAMPLE",
  "TEXTBOOK_EXERCISE_QA",
]);

function mapContentBlocksToStudyBlocks(
  rawBlocks: readonly { block_order?: number; block_type?: string; payload_json?: Record<string, unknown> }[] | undefined,
  fallbackTitle: string,
): StudyBlock[] {
  if (!Array.isArray(rawBlocks) || rawBlocks.length === 0) return [];
  const mapped: StudyBlock[] = [];
  rawBlocks.forEach((b, idx) => {
    const kind = STUDY_BLOCK_KINDS.has(b.block_type as StudyBlockKind)
      ? (b.block_type as StudyBlockKind)
      : "THEORY_SUMMARY";
    const payload = b.payload_json && typeof b.payload_json === "object" ? b.payload_json : {};
    const title =
      typeof payload.title === "string" && payload.title.trim()
        ? payload.title
        : typeof payload.heading === "string" && payload.heading.trim()
          ? payload.heading
          : fallbackTitle;
    const content =
      (typeof payload.problem === "string" && payload.problem) ||
      (typeof payload.content === "string" && payload.content) ||
      (typeof payload.body_md === "string" && payload.body_md) ||
      (typeof payload.markdown === "string" && payload.markdown) ||
      (typeof payload.text === "string" && payload.text) ||
      (typeof payload.latex === "string" && payload.latex) ||
      (typeof payload.formula === "string" && payload.formula) ||
      "";
    const steps = Array.isArray(payload.steps)
      ? payload.steps.filter((s: unknown): s is string => typeof s === "string")
      : undefined;
    const solutionContent =
      (typeof payload.solutionContent === "string" && payload.solutionContent) ||
      (typeof payload.solution_md === "string" && payload.solution_md) ||
      (typeof payload.solution === "string" && payload.solution) ||
      undefined;
    if (!content && (!steps || steps.length === 0)) return;
    mapped.push({
      id: `live-blk-${b.block_order ?? idx}`,
      kind,
      title,
      content,
      ...(steps && steps.length > 0 ? { steps } : {}),
      ...(solutionContent ? { solutionContent } : {}),
    });
  });
  return mapped;
}

export interface StudyHubShellProps {
  slug: string;
  initialDocument?: StudyDocumentPayload;
  initialSummaryMd?: string | null;
  initialUserTier?: UserTier;
  initialUiOverrides?: Partial<WorkspaceUiInput>;
  activeExamAttemptId?: string | null;
  fetchFn?: typeof fetch;
  apiBase?: string;
  /** Real public questions of this lesson's topic (SSR): crawlable links to /cau-hoi/[id] in the practice column. */
  practiceQuestions?: readonly LessonPracticeQuestion[];
  /** The previous / next published lesson in the SGK order of the subject. */
  lessonNeighbors?: LessonNeighbors | null;
  /** The subject page of this lesson (/hoc-lieu/mon/{code}). */
  subjectLink?: { readonly href: string; readonly label: string } | null;
}

export function StudyHubShell({
  slug,
  initialDocument,
  initialSummaryMd = null,
  initialUserTier = "FREE",
  initialUiOverrides,
  activeExamAttemptId = null,
  fetchFn,
  apiBase = "",
  practiceQuestions,
  lessonNeighbors = null,
  subjectLink = null,
}: StudyHubShellProps) {
  const [userTier, setUserTier] = useState<UserTier>(initialUserTier);
  const [doc, setDoc] = useState<StudyDocumentPayload>(() => initialDocument ?? createDemoStudyDocument(slug));
  const [summaryMd, setSummaryMd] = useState<string | null>(() => initialSummaryMd ?? null);
  const [learnerStreak, setLearnerStreak] = useState<number | null>(null);
  const [activeNodeId, setActiveNodeId] = useState<string>(doc.activeNodeId);
  const [errorNotes, setErrorNotes] = useState<readonly StudyHubErrorNoteItem[]>(doc.errorNotes);
  const [apiError, setApiError] = useState<string | null>(null);
  const [apiErrorStatus, setApiErrorStatus] = useState<number | null>(null);
  const [conflictDismissed, setConflictDismissed] = useState(false);

  useEffect(() => {
    // Even when `initialDocument` is provided via SSR, still sync personal error notes & learner progress if signed in.
    if (!shouldHydrateLive({ hasInitialData: false, apiBase })) return;
    let active = true;
    const needsContentFetch = !initialDocument;

    const notesPromise = workspaceCall<
      Array<{
        id?: string;
        question_version_id?: string;
        consecutive_correct_count?: number;
        status?: string;
        wrong_count?: number;
      }>
    >({
      url: "/api/v1/error-notes",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });

    const dashPromise = workspaceCall<{ active_streak?: number }>({
      url: "/api/v1/learners/me/dashboard",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });

    const contentPromise = needsContentFetch
      ? workspaceCall<{
          item?: { id?: string; slug?: string; access_tier?: string };
          version?: {
            title?: string;
            summary_md?: string | null;
            blocks?: readonly { block_order?: number; block_type?: string; payload_json?: Record<string, unknown> }[];
          };
          has_pdf?: boolean;
        }>({
          url: `/api/v1/content/by-slug/${encodeURIComponent(slug)}`,
          method: "GET",
          fetchFn,
          apiBase,
          redirectOn401: false,
        })
      : Promise.resolve(null);

    const searchPromise = needsContentFetch
      ? workspaceCall<{
          items?: Array<{ id?: string; entity_id?: string; title?: string; slug?: string; subject_code?: string }>;
        }>({
          url: `/api/v1/search?q=${encodeURIComponent(slug)}&limit=5`,
          method: "GET",
          fetchFn,
          apiBase,
          redirectOn401: false,
        })
      : Promise.resolve(null);

    void Promise.all([contentPromise, searchPromise, notesPromise, dashPromise]).then(
      ([contentRes, searchRes, notesRes, dashRes]) => {
        if (!active) return;
        const responses = [contentRes, searchRes, notesRes, dashRes].filter(
          (r): r is NonNullable<typeof r> => r !== null,
        );
        const errRes = responses.find((r) => !r.ok);
        if (errRes && !errRes.ok && errRes.status !== 404) {
          setApiError(errRes.error);
          setApiErrorStatus(errRes.status);
        }
        if (contentRes?.ok && contentRes.data?.item?.id) {
          const contentData = contentRes.data;
          const item = contentData.item!;
          const version = contentData.version;
          const resolvedTitle = version?.title || item.slug || slug;
          const mappedBlocks = mapContentBlocksToStudyBlocks(version?.blocks, resolvedTitle);
          if (version?.summary_md) {
            setSummaryMd(version.summary_md);
          }
          setDoc((prev) => ({
            ...prev,
            contentItemId: item.id!,
            slug: item.slug || prev.slug,
            title: resolvedTitle,
            requiresProAsset: item.access_tier !== undefined ? item.access_tier !== "FREE" : prev.requiresProAsset,
            previewPdfUrl: contentData.has_pdf ? `/api/v1/content/${item.id!}/preview.pdf` : null,
            rawAssetUrl: null,
            ...(mappedBlocks.length > 0 ? { blocks: mappedBlocks } : {}),
          }));
        } else if (searchRes?.ok && searchRes.data?.items && searchRes.data.items.length > 0) {
          const hit = searchRes.data.items[0]!;
          const resolvedId = hit.entity_id ?? hit.id;
          setDoc((prev) => ({
            ...prev,
            ...(resolvedId ? { contentItemId: resolvedId } : {}),
            ...(hit.title ? { title: hit.title } : {}),
          }));
        }
        if (notesRes.ok && Array.isArray(notesRes.data) && notesRes.data.length > 0) {
          setErrorNotes(
            notesRes.data.map((n, idx) => ({
              id: String(n.id ?? `en-${idx + 1}`),
              questionCode: String(n.question_version_id ?? `Q-${idx + 1}`).slice(0, 12),
              topicTitle: "Sổ tay câu sai thực tế (D05)",
              summaryLatex: `Số lần làm sai: ${n.wrong_count ?? 1}`,
              diagnosis: "Đồng bộ từ máy chủ /api/v1/error-notes — cần đúng liên tiếp 2 câu biến thể.",
              consecutiveCorrectCount: n.consecutive_correct_count ?? 0,
              status: n.status === "RESOLVED" ? "RESOLVED" : "ACTIVE",
              variantDrillPrompt: "Ôn tập biến thể tương tự trong Sổ tay câu sai",
              variantCorrectOptionKey: "A",
              variantOptions: [
                { key: "A", label: "Đáp án chuẩn" },
                { key: "B", label: "Phương án nhiễu" },
              ],
            })),
          );
        }
        if (dashRes.ok && typeof dashRes.data?.active_streak === "number") {
          setLearnerStreak(dashRes.data.active_streak);
        }
      },
    );
    return () => {
      active = false;
    };
  }, [apiBase, fetchFn, initialDocument, slug]);

  const uiResolution = useMemo(() => {
    const itemCount =
      doc.blocks.length === 0 && doc.practiceItems.length === 0 ? 0 : doc.blocks.length + doc.practiceItems.length;
    return resolveWorkspaceUiState({
      isLoading: false,
      itemCount,
      requiresProAsset: doc.requiresProAsset,
      userTier,
      previewPdfUrl: doc.previewPdfUrl,
      // Security: never expose rawAssetUrl while locked for FREE accounts.
      rawAssetUrl: doc.rawAssetUrl,
      ...initialUiOverrides,
      ...(conflictDismissed ? { isSequenceConflict409: false } : {}),
    });
  }, [doc, userTier, initialUiOverrides, conflictDismissed]);

  // tree items are real links (/hoc-lieu/{slug}): selecting one only marks it while the next page loads
  const handleSelectNode = (node: CurriculumTreeNode) => {
    setActiveNodeId(node.id);
  };

  const handleRecordIncorrect = (item: StudyPracticeItem) => {
    setErrorNotes((prev) => {
      const existingIdx = prev.findIndex((n) => n.id === `prac-err-${item.id}`);
      if (existingIdx >= 0) {
        return prev.map((n, idx) =>
          idx === existingIdx ? { ...n, consecutiveCorrectCount: 0, status: "ACTIVE" } : n,
        );
      }
      const nextNote: StudyHubErrorNoteItem = {
        id: `prac-err-${item.id}`,
        questionCode: item.id.toUpperCase(),
        topicTitle: doc.title,
        summaryLatex: item.promptLatex,
        diagnosis: "Làm sai trong lúc luyện tập tương tác — cần làm đúng liên tiếp 2 câu biến thể.",
        consecutiveCorrectCount: 0,
        status: "ACTIVE",
        variantDrillPrompt: item.promptLatex,
        variantCorrectOptionKey: "A",
        variantOptions: [
          { key: "A", label: "Đáp án chuẩn" },
          { key: "B", label: "Phương án nhiễu" },
        ],
      };
      return [nextNote, ...prev];
    });
  };

  return (
    <ErrorBoundary errorCode={uiResolution.kind === "ErrorBoundary" ? (initialUiOverrides?.fatalErrorCode ?? "LOAD_ERROR") : null}>
      <div className="min-h-screen bg-slate-50 text-slate-900">
        <H2EduHeader
          activeRoute="hoc-lieu"
          userTier={userTier}
          onTierChange={setUserTier}
        />

        {uiResolution.kind === "SequenceConflictModal" && (
          <SequenceConflictModal
            conflict={{
              questionVersionId: slug,
              questionLabel: doc.title,
              localPayload: { progress: "local" },
              serverPayload: { progress: "server" },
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

        {apiError && (
          <div className="mx-auto max-w-[1440px] px-4 pt-4">
            <WorkspaceApiAlert
              message={apiError}
              status={apiErrorStatus}
              onDismiss={() => setApiError(null)}
            />
          </div>
        )}

        {(summaryMd || learnerStreak !== null) && uiResolution.kind === "Ready" && (
          <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 pt-4">
            {summaryMd && (
              <div
                data-testid="study-ssr-summary"
                className="min-w-0 flex-1 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs text-slate-700 shadow-2xs"
              >
                <span className="mr-1.5 font-bold text-slate-900">Tóm tắt:</span>
                <SafeKatexText text={summaryMd} />
              </div>
            )}
            {learnerStreak !== null && (
              <div
                data-testid="study-learner-progress-pill"
                className="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-bold text-emerald-900"
              >
                Chuỗi học tập: {learnerStreak} ngày · Sổ tay lỗi: {errorNotes.length} mục
              </div>
            )}
          </div>
        )}

        {uiResolution.kind === "LoadingSkeleton" ? (
          <LoadingSkeleton title="Đang tải học liệu H2Edu..." />
        ) : uiResolution.kind === "ErrorBoundary" ? (
          <ErrorBoundary
            errorCode={initialUiOverrides?.fatalErrorCode ?? "STUDIO_LOAD_ERROR"}
            errorMessage={uiResolution.bannerMessage}
          />
        ) : uiResolution.kind === "LockedProPreview" ? (
          <main data-testid="workspace1-locked-pro-container" className="mx-auto max-w-4xl px-4 py-8">
            <LockedProPreview
              title={`Tài liệu PRO: ${doc.title}`}
              userTier={userTier}
              requiresProAsset={doc.requiresProAsset}
              previewPdfUrl={uiResolution.exposedAssetUrl}
              rawAssetUrl={null}
              onUpgradeClick={() => setUserTier("STUDENT_PRO")}
            />
            <div className="mt-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
              <h2 className="text-sm font-bold text-slate-900">
                Xem trước tối đa 2 trang đầu (PREVIEW_PDF)
              </h2>
              <p className="mt-1 text-xs text-slate-600">
                Tài khoản FREE chỉ được nạp đường dẫn xem trước bảo mật. Đường dẫn tài liệu gốc không được truyền xuống DOM.
              </p>
              {uiResolution.exposedAssetUrl ? (
                <div
                  data-testid="pro-preview-pdf-box"
                  className="mt-3 rounded-xl border border-dashed border-amber-300 bg-amber-50/60 p-4 text-xs text-amber-950"
                >
                  Đang mở khóa bản xem trước 2 trang: <code className="font-mono">{uiResolution.exposedAssetUrl}</code>
                </div>
              ) : (
                <p className="mt-2 text-xs text-slate-500">Chưa có bản PDF xem trước cho mục này.</p>
              )}
              <div className="mt-3">
                <ContentPreviewPdfButton
                  contentItemId={doc.contentItemId}
                  documentTitle={doc.title}
                  fetchFn={fetchFn}
                  apiBase={apiBase}
                />
              </div>
            </div>
          </main>
        ) : uiResolution.kind === "EmptyState" ? (
          <EmptyState
            title="Chưa có học liệu trong mục này"
            description="Chương hoặc bài học bạn chọn hiện chưa có khối lý thuyết và bài tập nào được xuất bản."
            actionLabel="Về Kho học liệu"
            onAction={() => {
              if (typeof window !== "undefined") window.location.assign(subjectLink?.href ?? "/hoc-lieu");
            }}
          />
        ) : (
          <main
            data-testid="workspace1-three-column-layout"
            className="mx-auto flex max-w-[1440px] flex-col gap-5 px-4 py-6 lg:flex-row lg:items-start"
          >
            <CurriculumTreeSidebar
              tree={doc.tree}
              activeNodeId={activeNodeId}
              onSelectNode={handleSelectNode}
            />

            <LessonPracticeColumn
              contentItemId={doc.contentItemId}
              title={doc.title}
              subjectLabel={doc.subjectLabel}
              gradeLabel={doc.gradeLabel}
              bookSeries={doc.bookSeries}
              blocks={doc.blocks}
              practiceItems={doc.practiceItems}
              fetchFn={fetchFn}
              apiBase={apiBase}
              onRecordIncorrect={handleRecordIncorrect}
              practiceQuestions={practiceQuestions}
              lessonNeighbors={lessonNeighbors}
              subjectLink={subjectLink}
            />

            <AiTutorErrorDrawer
              errorNotes={errorNotes}
              activeExamAttemptId={activeExamAttemptId}
              fetchFn={fetchFn}
              apiBase={apiBase}
            />
          </main>
        )}
      </div>
    </ErrorBoundary>
  );
}
