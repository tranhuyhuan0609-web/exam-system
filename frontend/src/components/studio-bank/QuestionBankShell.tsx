"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { StudioHeader } from "@/components/studio/StudioHeader";
import { DragDropQuestionWidget, resolveDragDropSpec } from "@/components/workspace/DragDropQuestionWidget";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import {
  AUTH_CHANGED_EVENT,
  canAccessStudioBank,
  getAuthSession,
  hasAuthToken,
  isDemoModeClient,
  type AuthSession,
  type ProblemDetail,
} from "@/lib/auth-client";
import type { UserTier } from "@/lib/ui-state-machine";
import {
  buildTaxonomyTree,
  getCascadingTaxonomySelection,
  getTaxonomyTrail,
} from "@/lib/taxonomy-tree";
import { fetchAllTaxonomyNodes, shouldHydrateLive, workspaceCall } from "@/lib/workspace-api";

export interface QuestionBankOption {
  readonly key?: string;
  readonly text?: string;
}

export interface QuestionBankListItem {
  readonly id: string;
  readonly tenant_id: string;
  readonly visibility_scope: string;
  readonly stable_code: string;
  readonly item_type: string;
  readonly primary_taxonomy_node_id: string | null;
  readonly curriculum_node_id: string | null;
  readonly exam_framework_tags: readonly string[];
  readonly difficulty_level: string;
  readonly current_version_id: string | null;
  readonly acquisition_status: string;
  readonly verification_status: string;
  readonly rights_status: string;
  readonly publication_status: string;
  readonly access_tier: string;
  readonly created_at: string;
  readonly version_id: string;
  readonly version_no: number;
  readonly is_immutable: boolean;
  readonly stimulus_id: string | null;
  readonly stem_text: string;
  readonly options: readonly QuestionBankOption[];
}

export interface QuestionVersionSummary {
  readonly id: string;
  readonly version_no: number;
  readonly is_immutable: boolean;
  readonly is_current: boolean;
  readonly change_reason: string;
  readonly created_by: string | null;
  readonly created_at: string;
}

export interface QuestionVersionDetail {
  readonly id: string;
  readonly question_id: string;
  readonly version_no: number;
  readonly stem: { readonly text?: string; readonly media?: unknown; readonly drag_drop?: unknown };
  readonly options: readonly QuestionBankOption[];
  readonly is_immutable: boolean;
  readonly content_hash: string;
  readonly change_reason: string;
  readonly created_at: string;
}

export interface QuestionDetailPayload {
  readonly question: Omit<
    QuestionBankListItem,
    "version_id" | "version_no" | "is_immutable" | "stimulus_id" | "stem_text" | "options"
  >;
  readonly shown_version: QuestionVersionDetail | null;
  readonly versions: readonly QuestionVersionSummary[];
}

export interface TaxonomyNodeOption {
  readonly id: string;
  readonly code: string;
  readonly name: string;
  readonly node_type: string;
  readonly code_path: string;
  readonly parent_id?: string | null;
}

interface QuestionListApiResponse {
  readonly items: readonly QuestionBankListItem[];
  readonly next_cursor: string | null;
  readonly has_more: boolean;
  readonly limit: number;
}

const ITEM_TYPE_LABELS: Readonly<Record<string, string>> = {
  SINGLE_CHOICE: "Trắc nghiệm (P.I)",
  MULTIPLE_SELECT: "Nhiều lựa chọn",
  CLUSTER_TRUE_FALSE: "Đúng / Sai (P.II)",
  SHORT_NUMERIC: "Trả lời ngắn (P.III)",
  ESSAY: "Tự luận",
  GROUP_STEM: "Chùm câu hỏi",
};

const DIFFICULTY_LABELS: Readonly<Record<string, string>> = {
  NB: "Nhận biết (NB)",
  TH: "Thông hiểu (TH)",
  VD: "Vận dụng (VD)",
  VDC: "Vận dụng cao (VDC)",
};

const PUBLICATION_BADGE_CLASS: Readonly<Record<string, string>> = {
  PUBLISHED: "bg-emerald-100 text-emerald-900 border-emerald-200",
  DRAFT: "bg-amber-100 text-amber-900 border-amber-200",
  ARCHIVED: "bg-slate-200 text-slate-700 border-slate-300",
};

interface PublishQuestionResponse {
  readonly question?: QuestionDetailPayload["question"];
  readonly version?: QuestionVersionDetail;
  readonly publication_id?: string;
  readonly event_id?: string;
}

interface PublishBlockedEntry {
  readonly id: string;
  readonly stableCode: string;
  readonly blockingCodes: readonly string[];
  readonly detail: string;
}

interface BulkPublishSummary {
  readonly total: number;
  readonly succeededCodes: readonly string[];
  readonly blocked: readonly PublishBlockedEntry[];
  readonly failed: readonly { readonly id: string; readonly stableCode: string; readonly error: string }[];
}

const BLOCKING_CODE_LABELS: Readonly<Record<string, string>> = {
  PUBLISH_NOT_VERIFIED: "Chưa thẩm định đạt chuẩn (verification_status chưa là VERIFIED)",
  PUBLISH_RIGHTS_BLOCKED: "Bản quyền chưa được khơi thông (còn PENDING_REVIEW / RESTRICTED)",
  PUBLISH_VERSION_NOT_REVIEWED: "Phiên bản nháp mới chưa có quyết định APPROVE từ người duyệt",
  PUBLISH_TAKEDOWN_ACTIVE: "Câu hỏi đang bị gỡ (TAKEN_DOWN / TAKEDOWN)",
  PUBLISH_MISSING_VERSION: "Chưa có phiên bản câu hỏi hợp lệ",
};

function extractBlockingCodes(problem?: ProblemDetail): string[] {
  if (!problem) return [];
  const raw = problem.extensions?.blocking_codes;
  if (Array.isArray(raw)) {
    return raw.map((c) => String(c).trim()).filter((c) => c.length > 0);
  }
  const reason = problem.extensions?.reason;
  if (typeof reason === "string" && reason.trim()) {
    return [reason.trim()];
  }
  if (problem.error_code === "PUBLISH_GATE_BLOCKED") {
    return ["PUBLISH_GATE_BLOCKED"];
  }
  return [];
}

function formatBlockingLabel(code: string): string {
  return BLOCKING_CODE_LABELS[code] ?? code;
}

const DEMO_TAXONOMY: readonly TaxonomyNodeOption[] = [
  {
    id: "demo-tax-bayes",
    code: "TOAN12_XAC_SUAT_BAYES",
    name: "Xác suất có điều kiện & Công thức Bayes",
    node_type: "TOPIC",
    code_path: "TOAN.12.XAC_SUAT.BAYES",
  },
];

const DEMO_QUESTIONS: readonly QuestionBankListItem[] = [
  {
    id: "demo-q-bayes-1",
    tenant_id: "demo-tenant",
    visibility_scope: "TENANT_PRIVATE",
    stable_code: "DEMO_C01_MCQ_001",
    item_type: "SINGLE_CHOICE",
    primary_taxonomy_node_id: "demo-tax-bayes",
    curriculum_node_id: null,
    exam_framework_tags: ["THPTQG_2025"],
    difficulty_level: "TH",
    current_version_id: "demo-v-1",
    acquisition_status: "AUTHORED",
    verification_status: "UNCHECKED",
    rights_status: "OWNED",
    publication_status: "DRAFT",
    access_tier: "FREE",
    created_at: "2026-11-15T00:00:00Z",
    version_id: "demo-v-1",
    version_no: 1,
    is_immutable: false,
    stimulus_id: null,
    stem_text: "Cho $P(A)=0.4$, $P(B|A)=0.7$ và $P(B|\\overline{A})=0.2$. Tính $P(A|B)$.",
    options: [
      { key: "A", text: "$\\frac{7}{10}$" },
      { key: "B", text: "$\\frac{1}{2}$" },
      { key: "C", text: "$\\frac{3}{5}$" },
      { key: "D", text: "$\\frac{2}{5}$" },
    ],
  },
];

function getAxisBadgeClass(kind: "verification" | "rights" | "visibility" | "acquisition", value: string): string {
  const v = value.toUpperCase();
  if (kind === "verification") {
    if (v === "VERIFIED") return "border-emerald-200 bg-emerald-50 text-emerald-800";
    if (v === "AUTO_VERIFIED") return "border-amber-200 bg-amber-50 text-amber-800";
    if (v === "DISPUTED" || v === "REJECTED") return "border-rose-200 bg-rose-50 text-rose-800";
    return "border-slate-200 bg-slate-100 text-slate-700";
  }
  if (kind === "rights") {
    if (v === "OWNED" || v === "LICENSED" || v === "ALLOWED_DERIVATIVE") {
      return "border-emerald-200 bg-emerald-50 text-emerald-800";
    }
    if (v === "PENDING_REVIEW") return "border-amber-200 bg-amber-50 text-amber-800";
    if (v === "RESTRICTED" || v === "TAKEDOWN") return "border-rose-200 bg-rose-50 text-rose-800";
    return "border-slate-200 bg-slate-100 text-slate-700";
  }
  if (kind === "visibility") {
    return v === "SYSTEM_PUBLIC"
      ? "border-indigo-200 bg-indigo-50 text-indigo-800"
      : "border-slate-200 bg-slate-100 text-slate-700";
  }
  return "border-sky-200 bg-sky-50 text-sky-800";
}

function QuestionAxesBadges({
  publicationStatus,
  verificationStatus,
  rightsStatus,
  visibilityScope,
  acquisitionStatus,
  testId,
}: {
  publicationStatus: string;
  verificationStatus: string;
  rightsStatus: string;
  visibilityScope: string;
  acquisitionStatus: string;
  testId?: string;
}) {
  const pubClass =
    PUBLICATION_BADGE_CLASS[publicationStatus] ?? "border-slate-200 bg-slate-100 text-slate-800";
  return (
    <div data-testid={testId} className="flex flex-wrap items-center gap-1.5">
      <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${pubClass}`}>
        XB: {publicationStatus}
      </span>
      <span
        className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${getAxisBadgeClass(
          "verification",
          verificationStatus,
        )}`}
      >
        TD: {verificationStatus}
      </span>
      <span
        className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${getAxisBadgeClass(
          "rights",
          rightsStatus,
        )}`}
      >
        BQ: {rightsStatus}
      </span>
      <span
        className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${getAxisBadgeClass(
          "visibility",
          visibilityScope,
        )}`}
      >
        PV: {visibilityScope}
      </span>
      <span
        className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${getAxisBadgeClass(
          "acquisition",
          acquisitionStatus,
        )}`}
      >
        NK: {acquisitionStatus}
      </span>
    </div>
  );
}

export interface QuestionBankShellProps {
  initialItems?: readonly QuestionBankListItem[];
  initialTaxonomy?: readonly TaxonomyNodeOption[];
  initialUserTier?: UserTier;
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function QuestionBankShell({
  initialItems,
  initialTaxonomy,
  initialUserTier = "TEACHER_PRO",
  fetchFn,
  apiBase = "",
}: QuestionBankShellProps) {
  const [userTier, setUserTier] = useState<UserTier>(initialUserTier);
  const [session, setSession] = useState<AuthSession | null>(null);
  const [hasToken, setHasToken] = useState(false);
  const [demoMode, setDemoMode] = useState(false);
  const [authChecked, setAuthChecked] = useState(false);

  const [items, setItems] = useState<readonly QuestionBankListItem[]>(() => initialItems ?? []);
  const [taxonomyNodes, setTaxonomyNodes] = useState<readonly TaxonomyNodeOption[]>(
    () => initialTaxonomy ?? [],
  );
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);

  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [itemType, setItemType] = useState("");
  const [difficultyLevel, setDifficultyLevel] = useState("");
  const [publicationStatus, setPublicationStatus] = useState("");
  const [selectedGradeKey, setSelectedGradeKey] = useState("");
  const [taxonomyNodeId, setTaxonomyNodeId] = useState("");
  const [verificationFilter, setVerificationFilter] = useState("");
  const [rightsFilter, setRightsFilter] = useState("");

  const [loadingList, setLoadingList] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [selectedQuestionId, setSelectedQuestionId] = useState<string | null>(null);
  const [detail, setDetail] = useState<QuestionDetailPayload | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [forkReason, setForkReason] = useState("Cập nhật diễn đạt câu hỏi");
  const [forkStemText, setForkStemText] = useState("");
  const [forking, setForking] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [approving, setApproving] = useState(false);
  const [publishBlockingCodes, setPublishBlockingCodes] = useState<readonly string[]>([]);
  const [selectedIds, setSelectedIds] = useState<ReadonlySet<string>>(() => new Set());
  const [bulkPublishing, setBulkPublishing] = useState(false);
  const [bulkApproving, setBulkApproving] = useState(false);
  const [bulkProgress, setBulkProgress] = useState<{ current: number; total: number } | null>(null);
  const [bulkSummary, setBulkSummary] = useState<BulkPublishSummary | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [apiError, setApiError] = useState<string | null>(null);
  const [apiErrorStatus, setApiErrorStatus] = useState<number | null>(null);
  const detailPanelRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    detailPanelRef.current?.scrollTo?.({ top: 0 });
  }, [detail?.question.id]);

  const roleSet = useMemo(
    () => new Set((session?.roles ?? []).map((r) => r.toUpperCase())),
    [session],
  );
  const canVerifyReview =
    roleSet.has("ADMIN") ||
    roleSet.has("PLATFORM_ADMIN") ||
    roleSet.has("SUPER_ADMIN") ||
    roleSet.has("TENANT_ADMIN") ||
    roleSet.has("REVIEWER");
  const canClearRights =
    roleSet.has("ADMIN") ||
    roleSet.has("PLATFORM_ADMIN") ||
    roleSet.has("SUPER_ADMIN") ||
    roleSet.has("TENANT_ADMIN");

  const taxonomyTree = useMemo(() => buildTaxonomyTree(taxonomyNodes), [taxonomyNodes]);
  const taxonomyById = taxonomyTree.byId;
  const cascadingTaxonomy = useMemo(
    () => getCascadingTaxonomySelection(taxonomyNodeId, taxonomyTree, selectedGradeKey),
    [taxonomyNodeId, taxonomyTree, selectedGradeKey],
  );

  const filteredItems = useMemo(() => {
    return items.filter((item) => {
      if (verificationFilter && item.verification_status !== verificationFilter) {
        return false;
      }
      if (rightsFilter && item.rights_status !== rightsFilter) {
        return false;
      }
      return true;
    });
  }, [items, rightsFilter, verificationFilter]);

  useEffect(() => {
    const syncAuth = () => {
      setSession(getAuthSession());
      setHasToken(hasAuthToken());
      setDemoMode(isDemoModeClient());
      setAuthChecked(true);
    };
    syncAuth();
    window.addEventListener(AUTH_CHANGED_EVENT, syncAuth);
    return () => window.removeEventListener(AUTH_CHANGED_EVENT, syncAuth);
  }, []);

  const loadTaxonomy = useCallback(async () => {
    if (!shouldHydrateLive({ hasInitialData: Boolean(initialTaxonomy), apiBase })) {
      if (isDemoModeClient() && !initialTaxonomy) {
        setTaxonomyNodes(DEMO_TAXONOMY);
      }
      return;
    }
    const res = await fetchAllTaxonomyNodes<TaxonomyNodeOption>({
      fetchFn,
      apiBase,
      limit: 100,
    });
    if (res.ok && res.items.length > 0) {
      setTaxonomyNodes(res.items);
    }
  }, [apiBase, fetchFn, initialTaxonomy]);

  const buildQuestionsUrl = useCallback(
    (cursor?: string | null) => {
      const params = new URLSearchParams();
      params.set("limit", "20");
      if (appliedSearch.trim()) params.set("q", appliedSearch.trim());
      if (itemType === "DRAG_DROP") {
        params.set("tag", "DRAG_DROP");
      } else if (itemType) {
        params.set("item_type", itemType);
      }
      if (difficultyLevel) params.set("difficulty_level", difficultyLevel);
      if (publicationStatus) params.set("publication_status", publicationStatus);
      if (taxonomyNodeId) params.set("taxonomy_node_id", taxonomyNodeId);
      if (cursor) params.set("cursor", cursor);
      return `/api/v1/questions?${params.toString()}`;
    },
    [appliedSearch, difficultyLevel, itemType, publicationStatus, taxonomyNodeId],
  );

  const loadQuestions = useCallback(
    async (cursor?: string | null, append = false) => {
      if (initialItems) return;
      const isDemo = isDemoModeClient();
      const canLive = shouldHydrateLive({ hasInitialData: false, apiBase });
      if (!canLive) {
        if (isDemo) {
          setItems(DEMO_QUESTIONS);
          setNextCursor(null);
          setHasMore(false);
        } else {
          setItems([]);
          setNextCursor(null);
          setHasMore(false);
        }
        return;
      }

      if (append) {
        setLoadingMore(true);
      } else {
        setLoadingList(true);
      }
      setApiError(null);
      setApiErrorStatus(null);

      const res = await workspaceCall<QuestionListApiResponse>({
        url: buildQuestionsUrl(cursor),
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      });

      if (append) {
        setLoadingMore(false);
      } else {
        setLoadingList(false);
      }

      if (!res.ok) {
        setApiError(res.error);
        setApiErrorStatus(res.status);
        return;
      }

      const incoming = Array.isArray(res.data?.items) ? res.data.items : [];
      setItems((prev) => (append ? [...prev, ...incoming] : incoming));
      setNextCursor(res.data?.next_cursor ?? null);
      setHasMore(Boolean(res.data?.has_more));
    },
    [apiBase, buildQuestionsUrl, fetchFn, initialItems],
  );

  const isForbiddenRole = authChecked && hasToken && session !== null && !demoMode && !initialItems && !canAccessStudioBank(session);

  useEffect(() => {
    if (!authChecked || isForbiddenRole) return;
    void loadTaxonomy();
  }, [authChecked, isForbiddenRole, loadTaxonomy, hasToken]);

  useEffect(() => {
    if (!authChecked || isForbiddenRole) return;
    void loadQuestions(null, false);
  }, [authChecked, loadQuestions, hasToken]);

  const handleSelectQuestion = useCallback(
    async (item: QuestionBankListItem) => {
      setSelectedQuestionId(item.id);
      setFeedback(null);
      setApiError(null);
      setApiErrorStatus(null);
      setPublishBlockingCodes([]);

      if (isDemoModeClient() || !hasAuthToken()) {
        setDetail({
          question: item,
          shown_version: {
            id: item.version_id,
            question_id: item.id,
            version_no: item.version_no,
            stem: { text: item.stem_text },
            options: item.options,
            is_immutable: item.is_immutable,
            content_hash: "demo-hash",
            change_reason: "Bản xem thử",
            created_at: item.created_at,
          },
          versions: [
            {
              id: item.version_id,
              version_no: item.version_no,
              is_immutable: item.is_immutable,
              is_current: true,
              change_reason: "Bản xem thử",
              created_by: null,
              created_at: item.created_at,
            },
          ],
        });
        setForkStemText(item.stem_text);
        return;
      }

      setLoadingDetail(true);
      const res = await workspaceCall<QuestionDetailPayload>({
        url: `/api/v1/questions/${item.id}`,
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      setLoadingDetail(false);

      if (!res.ok) {
        setApiError(res.error);
        setApiErrorStatus(res.status);
        return;
      }

      if (!res.data) {
        setApiError("Phản hồi API chi tiết câu hỏi trống.");
        return;
      }

      setDetail(res.data);
      setForkStemText(res.data.shown_version?.stem?.text ?? item.stem_text);
    },
    [apiBase, fetchFn],
  );

  const handleCreateVersionFork = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!selectedQuestionId) return;
    if (!forkReason.trim()) {
      setApiError("Vui lòng nhập lý do tạo phiên bản nháp mới.");
      setApiErrorStatus(422);
      return;
    }

    setForking(true);
    setFeedback(null);
    setApiError(null);
    setApiErrorStatus(null);

    const res = await workspaceCall<QuestionVersionDetail>({
      url: `/api/v1/questions/${selectedQuestionId}/versions`,
      method: "POST",
      json: {
        change_reason: forkReason.trim(),
        ...(forkStemText.trim() ? { stem_text: forkStemText.trim() } : {}),
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setForking(false);

    if (!res.ok) {
      setApiError(res.error);
      setApiErrorStatus(res.status);
      return;
    }

    setFeedback(`Đã tạo phiên bản nháp v${res.data?.version_no ?? "mới"} cho câu hỏi.`);
    await loadQuestions(null, false);
    const refreshed = await workspaceCall<QuestionDetailPayload>({
      url: `/api/v1/questions/${selectedQuestionId}`,
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    if (refreshed.ok && refreshed.data) {
      setDetail(refreshed.data);
      setForkStemText(refreshed.data.shown_version?.stem?.text ?? forkStemText);
    }
  };

  const applyPublishedQuestionState = useCallback(
    (questionId: string, payload?: PublishQuestionResponse) => {
      const updatedQuestion = payload?.question;
      const updatedVersion = payload?.version;
      const nextPublicationStatus = updatedQuestion?.publication_status ?? "PUBLISHED";
      const nextVerificationStatus = updatedQuestion?.verification_status;
      const nextRightsStatus = updatedQuestion?.rights_status;
      const nextCurrentVersionId = updatedVersion?.id ?? updatedQuestion?.current_version_id;

      setItems((prev) =>
        prev.map((item) => {
          if (item.id !== questionId) return item;
          return {
            ...item,
            publication_status: nextPublicationStatus,
            ...(nextVerificationStatus ? { verification_status: nextVerificationStatus } : {}),
            ...(nextRightsStatus ? { rights_status: nextRightsStatus } : {}),
            ...(nextCurrentVersionId ? { current_version_id: nextCurrentVersionId, version_id: nextCurrentVersionId } : {}),
            ...(updatedVersion ? { version_no: updatedVersion.version_no, is_immutable: updatedVersion.is_immutable } : { is_immutable: true }),
          };
        }),
      );

      setDetail((prev) => {
        if (!prev || prev.question.id !== questionId) return prev;
        return {
          ...prev,
          question: {
            ...prev.question,
            ...(updatedQuestion ?? {}),
            publication_status: nextPublicationStatus,
          },
          shown_version: prev.shown_version
            ? {
                ...prev.shown_version,
                ...(updatedVersion && prev.shown_version.id === updatedVersion.id
                  ? { is_immutable: updatedVersion.is_immutable }
                  : prev.shown_version.id === nextCurrentVersionId || !nextCurrentVersionId
                    ? { is_immutable: true }
                    : {}),
              }
            : null,
          versions: prev.versions.map((ver) => {
            if (updatedVersion && ver.id === updatedVersion.id) {
              return { ...ver, is_immutable: updatedVersion.is_immutable, is_current: true };
            }
            if (!updatedVersion) {
              return ver.is_current ? { ...ver, is_immutable: true } : ver;
            }
            return { ...ver, is_current: ver.id === updatedVersion.id };
          }),
        };
      });
    },
    [],
  );

  const handlePublishSelected = async () => {
    if (!detail) return;
    const questionId = detail.question.id;
    const stableCode = detail.question.stable_code;

    setPublishing(true);
    setFeedback(null);
    setApiError(null);
    setApiErrorStatus(null);
    setPublishBlockingCodes([]);

    const res = await workspaceCall<PublishQuestionResponse>({
      url: `/api/v1/questions/${encodeURIComponent(questionId)}/publish`,
      method: "POST",
      json: {},
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setPublishing(false);

    if (!res.ok) {
      const codes = extractBlockingCodes(res.problem);
      setPublishBlockingCodes(codes);
      const codeSuffix = codes.length > 0 ? ` [blocking_codes: ${codes.join(", ")}]` : "";
      setApiError(`${res.error}${codeSuffix}`);
      setApiErrorStatus(res.status);
      return;
    }

    applyPublishedQuestionState(questionId, res.data);
    setFeedback(`Đã xuất bản câu hỏi ${stableCode} (PUBLISHED).`);
  };

  const applyQuestionAxesState = useCallback(
    (questionId: string, updated: Partial<QuestionDetailPayload["question"]>) => {
      setItems((prev) =>
        prev.map((item) =>
          item.id === questionId
            ? {
                ...item,
                ...(updated.verification_status ? { verification_status: updated.verification_status } : {}),
                ...(updated.rights_status ? { rights_status: updated.rights_status } : {}),
                ...(updated.publication_status ? { publication_status: updated.publication_status } : {}),
              }
            : item,
        ),
      );
      setDetail((prev) =>
        prev && prev.question.id === questionId
          ? { ...prev, question: { ...prev.question, ...updated } }
          : prev,
      );
    },
    [],
  );

  const approveQuestionGates = useCallback(
    async (
      target: Pick<QuestionBankListItem, "id" | "stable_code" | "verification_status" | "rights_status">,
    ): Promise<{ ok: true } | { ok: false; error: string; status: number | null }> => {
      if (target.rights_status === "PENDING_REVIEW" && canClearRights) {
        const rightsRes = await workspaceCall<QuestionDetailPayload["question"]>({
          url: `/api/v1/questions/${encodeURIComponent(target.id)}/rights`,
          method: "POST",
          json: {
            rights_status: "ALLOWED_DERIVATIVE",
            reason: "Rà soát học liệu THPT đạt chuẩn bản quyền chuyển thể",
          },
          fetchFn,
          apiBase,
          redirectOn401: false,
        });
        if (!rightsRes.ok) {
          return { ok: false, error: rightsRes.error, status: rightsRes.status };
        }
        if (rightsRes.data) {
          applyQuestionAxesState(target.id, rightsRes.data);
        }
      }

      if (target.verification_status !== "VERIFIED" && canVerifyReview) {
        const verifyRes = await workspaceCall<QuestionDetailPayload["question"]>({
          url: `/api/v1/questions/${encodeURIComponent(target.id)}/verify`,
          method: "POST",
          json: { reason: "Đã thẩm định nội dung, công thức và đáp án câu hỏi" },
          fetchFn,
          apiBase,
          redirectOn401: false,
        });
        if (!verifyRes.ok) {
          return { ok: false, error: verifyRes.error, status: verifyRes.status };
        }
        if (verifyRes.data) {
          applyQuestionAxesState(target.id, verifyRes.data);
        }
      }
      return { ok: true };
    },
    [apiBase, applyQuestionAxesState, canClearRights, canVerifyReview, fetchFn],
  );

  const handleApproveSelected = async () => {
    if (!detail) return;
    setApproving(true);
    setFeedback(null);
    setApiError(null);
    setApiErrorStatus(null);
    const outcome = await approveQuestionGates(detail.question);
    setApproving(false);
    if (!outcome.ok) {
      setApiError(outcome.error);
      setApiErrorStatus(outcome.status);
      return;
    }
    setPublishBlockingCodes([]);
    setFeedback(
      `Đã duyệt & gỡ chặn gate cho ${detail.question.stable_code} (VERIFIED / ALLOWED_DERIVATIVE). Bấm 'Xuất bản (Publish)' để phát hành.`,
    );
  };

  const handleBulkApprove = async () => {
    const targets = items.filter((item) => selectedIds.has(item.id));
    if (targets.length === 0) return;

    setBulkApproving(true);
    setBulkProgress({ current: 0, total: targets.length });
    setFeedback(null);
    setApiError(null);
    setApiErrorStatus(null);

    let okCount = 0;
    const failures: string[] = [];
    let firstStatus: number | null = null;

    for (let i = 0; i < targets.length; i += 1) {
      const target = targets[i]!;
      setBulkProgress({ current: i + 1, total: targets.length });
      const res = await approveQuestionGates(target);
      if (res.ok) {
        okCount += 1;
      } else {
        if (firstStatus === null) firstStatus = res.status;
        failures.push(`${target.stable_code}: ${res.error}`);
      }
    }

    setBulkApproving(false);
    setBulkProgress(null);

    if (okCount > 0) {
      setFeedback(
        `Đã thẩm định & khơi thông bản quyền ${okCount}/${targets.length} câu. Giờ anh có thể bấm 'Xuất bản hàng loạt'.`,
      );
    }
    if (failures.length > 0) {
      setApiError(`Duyệt hàng loạt: ${okCount} thành công, ${failures.length} lỗi: ${failures.join("; ")}`);
      setApiErrorStatus(firstStatus);
    }
  };

  const toggleSelectId = useCallback((questionId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(questionId)) {
        next.delete(questionId);
      } else {
        next.add(questionId);
      }
      return next;
    });
  }, []);

  const allVisibleSelected =
    filteredItems.length > 0 && filteredItems.every((item) => selectedIds.has(item.id));

  const toggleSelectAllVisible = () => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (allVisibleSelected) {
        for (const item of filteredItems) next.delete(item.id);
      } else {
        for (const item of filteredItems) next.add(item.id);
      }
      return next;
    });
  };

  const handleBulkPublish = async () => {
    const targets = items.filter((item) => selectedIds.has(item.id));
    if (targets.length === 0 || bulkPublishing || publishing) return;

    setBulkPublishing(true);
    setBulkProgress({ current: 0, total: targets.length });
    setBulkSummary(null);
    setFeedback(null);
    setApiError(null);
    setApiErrorStatus(null);

    const succeededIds: string[] = [];
    const succeededCodes: string[] = [];
    const blocked: PublishBlockedEntry[] = [];
    const failed: { id: string; stableCode: string; error: string }[] = [];
    let firstFailureStatus: number | null = null;

    for (let i = 0; i < targets.length; i += 1) {
      const target = targets[i]!;
      setBulkProgress({ current: i + 1, total: targets.length });

      const res = await workspaceCall<PublishQuestionResponse>({
        url: `/api/v1/questions/${encodeURIComponent(target.id)}/publish`,
        method: "POST",
        json: {},
        fetchFn,
        apiBase,
        redirectOn401: false,
      });

      if (res.ok) {
        applyPublishedQuestionState(target.id, res.data);
        succeededIds.push(target.id);
        succeededCodes.push(target.stable_code);
      } else {
        if (firstFailureStatus === null) firstFailureStatus = res.status;
        const codes = extractBlockingCodes(res.problem);
        if (
          codes.length > 0 ||
          res.problem.error_code === "PUBLISH_GATE_BLOCKED" ||
          res.status === 422
        ) {
          blocked.push({
            id: target.id,
            stableCode: target.stable_code,
            blockingCodes: codes.length > 0 ? codes : ["PUBLISH_GATE_BLOCKED"],
            detail: res.problem.detail ?? res.error,
          });
        } else {
          failed.push({
            id: target.id,
            stableCode: target.stable_code,
            error: res.error,
          });
        }
      }
    }

    setBulkPublishing(false);
    setBulkProgress(null);

    if (succeededIds.length > 0) {
      const doneSet = new Set(succeededIds);
      setSelectedIds((prev) => {
        const next = new Set(prev);
        for (const id of doneSet) next.delete(id);
        return next;
      });
    }

    setBulkSummary({
      total: targets.length,
      succeededCodes,
      blocked,
      failed,
    });

    if (succeededCodes.length > 0) {
      const extraParts: string[] = [];
      if (blocked.length > 0) extraParts.push(`${blocked.length} câu bị Publish Gate chặn`);
      if (failed.length > 0) extraParts.push(`${failed.length} câu lỗi hệ thống`);
      const suffix = extraParts.length > 0 ? ` (${extraParts.join(", ")})` : "";
      setFeedback(`Xuất bản hàng loạt: thành công ${succeededCodes.length}/${targets.length} câu${suffix}.`);
    }

    if (blocked.length > 0 || failed.length > 0) {
      const blockedDesc = blocked
        .map((b) => `${b.stableCode}: [${b.blockingCodes.join(", ")}]`)
        .join("; ");
      const failedDesc = failed.map((f) => `${f.stableCode}: ${f.error}`).join("; ");
      const details = [blockedDesc, failedDesc].filter(Boolean).join(" | ");
      setApiError(
        `Xuất bản hàng loạt: ${succeededCodes.length} thành công, ${blocked.length} bị chặn gate${
          failed.length > 0 ? `, ${failed.length} lỗi` : ""
        }. ${details}`,
      );
      setApiErrorStatus(blocked.length > 0 ? 422 : firstFailureStatus);
    }
  };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (target) {
        const tag = target.tagName;
        if (target.isContentEditable || tag === "TEXTAREA" || tag === "SELECT") {
          return;
        }
        if (tag === "INPUT") {
          const inputType = (target as HTMLInputElement).type.toLowerCase();
          if (inputType !== "checkbox" && inputType !== "radio" && inputType !== "button") {
            return;
          }
        }
      }

      const key = event.key.toLowerCase();
      if (key !== "j" && key !== "k") return;
      if (filteredItems.length === 0) return;

      event.preventDefault();
      const currentIdx = selectedQuestionId
        ? filteredItems.findIndex((item) => item.id === selectedQuestionId)
        : -1;
      const targetIdx =
        key === "j"
          ? currentIdx < 0
            ? 0
            : Math.min(currentIdx + 1, filteredItems.length - 1)
          : currentIdx < 0
            ? 0
            : Math.max(currentIdx - 1, 0);
      const nextItem = filteredItems[targetIdx];
      if (nextItem) {
        void handleSelectQuestion(nextItem);
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [filteredItems, handleSelectQuestion, selectedQuestionId]);

  const handleSearchSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setAppliedSearch(searchInput);
  };

  const handleResetFilters = () => {
    setSearchInput("");
    setAppliedSearch("");
    setItemType("");
    setDifficultyLevel("");
    setPublicationStatus("");
    setSelectedGradeKey("");
    setTaxonomyNodeId("");
    setVerificationFilter("");
    setRightsFilter("");
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <StudioHeader
        activeRoute="ws4-question-bank"
        userTier={userTier}
        onTierChange={setUserTier}
      />

      <main className="mx-auto max-w-[1600px] space-y-5 px-4 py-6">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-extrabold tracking-tight text-slate-900">
                Ngân hàng Câu hỏi C01
              </h1>
              <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-bold text-emerald-800">
                Zero Answer Leak (Không lộ đáp án)
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-600">
              Tra cứu câu hỏi của tenant & kho công khai đã xuất bản (RLS an toàn), xem lịch sử phiên bản và rẽ nhánh bản nháp.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Link
              href="/studio/imports"
              className="rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50"
            >
              Nạp đề PDF & Duyệt BBox
            </Link>
            <Link
              href="/studio/questions/new"
              className="rounded-xl bg-indigo-700 px-3.5 py-2 text-xs font-bold text-white shadow-xs hover:bg-indigo-800"
            >
              + Soạn câu hỏi mới (C01)
            </Link>
          </div>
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
            data-testid="question-bank-feedback"
            className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-semibold text-emerald-900"
          >
            {feedback}
          </div>
        )}

        {!hasToken && !demoMode && !initialItems && (
          <section
            data-testid="question-bank-auth-prompt"
            className="rounded-2xl border border-amber-200 bg-amber-50/80 p-5 text-sm text-amber-950"
          >
            <p className="font-bold">Cần đăng nhập tài khoản Quản trị viên để xem Ngân hàng Câu hỏi live</p>
            <p className="mt-1 text-xs text-amber-900">
              API <code>GET /api/v1/questions</code> chỉ cấp quyền cho{" "}
              <code>ADMIN / TENANT_ADMIN / CONTENT_AUTHOR</code> (giáo viên và học sinh sẽ nhận HTTP 403). Đăng nhập
              tài khoản quản trị tại trang đăng nhập để tải dữ liệu PostgreSQL thật.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Link
                href="/dang-nhap"
                className="rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-bold text-white hover:bg-amber-800"
              >
                Đi tới Đăng nhập
              </Link>
              <Link
                href="/studio/questions?demo=1"
                className="rounded-xl border border-amber-300 bg-white px-3.5 py-2 text-xs font-bold text-amber-900 hover:bg-amber-100/60"
              >
                Xem dữ liệu mẫu (?demo=1)
              </Link>
            </div>
          </section>
        )}

        {isForbiddenRole ? (
          <section
            data-testid="question-bank-forbidden"
            className="rounded-2xl border border-rose-200 bg-rose-50 p-6 text-sm text-rose-950"
          >
            <h2 className="text-base font-extrabold text-rose-900">
              Không có quyền truy cập Ngân hàng câu hỏi C01 (HTTP 403)
            </h2>
            <p className="mt-1 text-xs text-rose-800">
              Chỉ tài khoản Quản trị viên (<code>ADMIN</code> / <code>TENANT_ADMIN</code> / <code>PLATFORM_ADMIN</code>)
              mới có quyền xem và quản lý Ngân hàng câu hỏi. Giáo viên có thể tạo đề riêng tại Workspace 5.
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <Link
                href="/teacher/exam-builder"
                className="rounded-xl bg-slate-900 px-3.5 py-2 text-xs font-bold text-white hover:bg-slate-800"
              >
                Tới Tạo đề &amp; Ma trận
              </Link>
              <Link
                href="/"
                className="rounded-xl border border-rose-300 bg-white px-3.5 py-2 text-xs font-bold text-rose-900 hover:bg-rose-100"
              >
                Về Trang chủ
              </Link>
            </div>
          </section>
        ) : (
          <>

        <section
          aria-label="Bộ lọc Ngân hàng câu hỏi"
          className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
        >
          <form onSubmit={handleSearchSubmit} className="grid gap-3 md:grid-cols-6">
            <div className="md:col-span-2">
              <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                Tìm mã hoặc nội dung câu
              </label>
              <input
                type="search"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="VD: DEMO_C01, Bayes, mol..."
                data-testid="qb-search-input"
                className="w-full rounded-xl border border-slate-300 px-3 py-2 text-xs focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                Dạng câu hỏi
              </label>
              <select
                value={itemType}
                onChange={(e) => setItemType(e.target.value)}
                data-testid="qb-item-type-select"
                className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs"
              >
                <option value="">Tất cả dạng</option>
                {Object.entries(ITEM_TYPE_LABELS).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
                <option value="DRAG_DROP">Kéo thả (Điền từ / Nối bảng)</option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                Mức độ (Bloom)
              </label>
              <select
                value={difficultyLevel}
                onChange={(e) => setDifficultyLevel(e.target.value)}
                data-testid="qb-difficulty-select"
                className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs"
              >
                <option value="">Tất cả mức độ</option>
                {Object.entries(DIFFICULTY_LABELS).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                Trạng thái xuất bản
              </label>
              <select
                value={publicationStatus}
                onChange={(e) => setPublicationStatus(e.target.value)}
                data-testid="qb-status-select"
                className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs"
              >
                <option value="">Tất cả trạng thái</option>
                <option value="DRAFT">Bản nháp (DRAFT)</option>
                <option value="READY">Sẵn sàng (READY)</option>
                <option value="PUBLISHED">Đã xuất bản (PUBLISHED)</option>
                <option value="ARCHIVED">Lưu trữ (ARCHIVED)</option>
                <option value="TAKEN_DOWN">Đã gỡ (TAKEN_DOWN)</option>
              </select>
            </div>

            <div className="md:col-span-6 rounded-xl border border-slate-200 bg-slate-50/70 p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <label className="text-[11px] font-bold uppercase tracking-wide text-slate-700">
                  Chủ đề phân cấp (Lớp → Môn → Chương → Bài → Dạng)
                </label>
                {(taxonomyNodeId || selectedGradeKey) && (
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedGradeKey("");
                      setTaxonomyNodeId("");
                    }}
                    className="text-[11px] font-semibold text-indigo-700 hover:underline"
                  >
                    Bỏ lọc chủ đề
                  </button>
                )}
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
                <div>
                  <label className="mb-1 block text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    1. Lớp
                  </label>
                  <select
                    value={cascadingTaxonomy.gradeKey}
                    onChange={(e) => {
                      setSelectedGradeKey(e.target.value);
                      setTaxonomyNodeId("");
                    }}
                    data-testid="qb-taxonomy-grade-select"
                    className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs"
                  >
                    <option value="">Tất cả lớp</option>
                    {cascadingTaxonomy.gradeLevelOptions.map((g) => (
                      <option key={g.key} value={g.key}>
                        {g.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    2. Môn
                  </label>
                  <select
                    value={cascadingTaxonomy.gradeId}
                    disabled={!cascadingTaxonomy.gradeKey || cascadingTaxonomy.gradeOptions.length === 0}
                    onChange={(e) => setTaxonomyNodeId(e.target.value)}
                    data-testid="qb-taxonomy-select"
                    className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs disabled:bg-slate-100 disabled:text-slate-400"
                  >
                    <option value="">
                      {cascadingTaxonomy.gradeKey ? "Tất cả môn" : "Chọn lớp trước"}
                    </option>
                    {cascadingTaxonomy.gradeOptions.map((node) => (
                      <option key={node.id} value={node.id}>
                        {node.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    3. Chương
                  </label>
                  <select
                    value={cascadingTaxonomy.chapterId}
                    disabled={!cascadingTaxonomy.gradeId || cascadingTaxonomy.chapterOptions.length === 0}
                    onChange={(e) => setTaxonomyNodeId(e.target.value || cascadingTaxonomy.gradeId)}
                    data-testid="qb-taxonomy-chapter-select"
                    className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs disabled:bg-slate-100 disabled:text-slate-400"
                  >
                    <option value="">
                      {cascadingTaxonomy.gradeId ? "Tất cả chương" : "Chọn môn trước"}
                    </option>
                    {cascadingTaxonomy.chapterOptions.map((node) => (
                      <option key={node.id} value={node.id}>
                        {node.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    4. Bài
                  </label>
                  <select
                    value={cascadingTaxonomy.lessonId}
                    disabled={!cascadingTaxonomy.chapterId || cascadingTaxonomy.lessonOptions.length === 0}
                    onChange={(e) => setTaxonomyNodeId(e.target.value || cascadingTaxonomy.chapterId)}
                    data-testid="qb-taxonomy-lesson-select"
                    className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs disabled:bg-slate-100 disabled:text-slate-400"
                  >
                    <option value="">
                      {cascadingTaxonomy.chapterId ? "Tất cả bài" : "Chọn chương trước"}
                    </option>
                    {cascadingTaxonomy.lessonOptions.map((node) => (
                      <option key={node.id} value={node.id}>
                        {node.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    5. Dạng
                  </label>
                  <select
                    value={cascadingTaxonomy.skillId}
                    disabled={!cascadingTaxonomy.lessonId || cascadingTaxonomy.skillOptions.length === 0}
                    onChange={(e) => setTaxonomyNodeId(e.target.value || cascadingTaxonomy.lessonId)}
                    data-testid="qb-taxonomy-skill-select"
                    className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs disabled:bg-slate-100 disabled:text-slate-400"
                  >
                    <option value="">
                      {cascadingTaxonomy.lessonId
                        ? cascadingTaxonomy.skillOptions.length > 0
                          ? "Tất cả dạng"
                          : "Theo bài (chưa tách dạng)"
                        : "Chọn bài trước"}
                    </option>
                    {cascadingTaxonomy.skillOptions.map((node) => (
                      <option key={node.id} value={node.id}>
                        {node.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </div>

            <div className="md:col-span-2">
              <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                Thẩm định (trang đã tải)
              </label>
              <select
                value={verificationFilter}
                onChange={(e) => setVerificationFilter(e.target.value)}
                data-testid="qb-verification-select"
                className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs"
              >
                <option value="">Mọi trạng thái thẩm định</option>
                <option value="VERIFIED">Đã thẩm định (VERIFIED)</option>
                <option value="AUTO_VERIFIED">Tự động đối chiếu (AUTO_VERIFIED)</option>
                <option value="UNCHECKED">Chưa kiểm tra (UNCHECKED)</option>
                <option value="DISPUTED">Đang tranh chấp (DISPUTED)</option>
                <option value="REJECTED">Từ chối (REJECTED)</option>
              </select>
            </div>

            <div className="md:col-span-2">
              <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
                Bản quyền (trang đã tải)
              </label>
              <select
                value={rightsFilter}
                onChange={(e) => setRightsFilter(e.target.value)}
                data-testid="qb-rights-select"
                className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs"
              >
                <option value="">Mọi trạng thái bản quyền</option>
                <option value="OWNED">Sở hữu (OWNED)</option>
                <option value="LICENSED">Cấp phép (LICENSED)</option>
                <option value="ALLOWED_DERIVATIVE">Chuyển thể hợp lệ (ALLOWED_DERIVATIVE)</option>
                <option value="PENDING_REVIEW">Chờ rà soát (PENDING_REVIEW)</option>
                <option value="RESTRICTED">Hạn chế (RESTRICTED)</option>
                <option value="TAKEDOWN">Gỡ bản quyền (TAKEDOWN)</option>
              </select>
            </div>

            <div className="flex flex-wrap items-center gap-2 md:col-span-6">
              <button
                type="submit"
                data-testid="qb-apply-filter-btn"
                className="rounded-xl bg-indigo-700 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-indigo-800"
              >
                Áp dụng lọc
              </button>
              <button
                type="button"
                onClick={handleResetFilters}
                className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Xóa bộ lọc
              </button>
              <span className="ml-auto text-xs text-slate-500">
                {session
                  ? `Đang xem với quyền ${session.roles.join(", ")}`
                  : demoMode
                    ? "Chế độ Demo cục bộ"
                    : "Chưa đăng nhập"}
              </span>
            </div>
          </form>
        </section>

        <div className="grid gap-5 lg:grid-cols-12">
          <section className="space-y-3 lg:col-span-7" aria-label="Danh sách câu hỏi">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-slate-200 bg-white px-4 py-2.5 text-xs shadow-xs">
              <label className="flex cursor-pointer items-center gap-2 font-semibold text-slate-700">
                <input
                  type="checkbox"
                  checked={allVisibleSelected}
                  onChange={toggleSelectAllVisible}
                  disabled={filteredItems.length === 0 || bulkPublishing}
                  data-testid="qb-select-all-checkbox"
                  className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                <span>Chọn tất cả ({filteredItems.length} câu đang hiển thị)</span>
              </label>
              <span
                data-testid="qb-keyboard-hint"
                className="rounded-lg bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600"
              >
                Phím tắt duyệt nhanh: <kbd className="font-mono font-bold">j</kbd> /{" "}
                <kbd className="font-mono font-bold">k</kbd> chuyển câu
              </span>
            </div>

            {selectedIds.size > 0 && (
              <div
                data-testid="qb-bulk-bar"
                className="sticky top-36 z-10 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-indigo-300 bg-indigo-50/95 px-4 py-3 text-xs shadow-sm backdrop-blur"
              >
                <div className="font-bold text-indigo-950">
                  Đã chọn <span data-testid="qb-bulk-count">{selectedIds.size}</span> câu hỏi
                  {bulkProgress && (
                    <span className="ml-2 font-medium text-indigo-700">
                      (Đang xử lý {bulkProgress.current}/{bulkProgress.total}...)
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleBulkPublish()}
                    disabled={bulkPublishing || bulkApproving || publishing || !hasToken}
                    data-testid="qb-bulk-publish-btn"
                    className="rounded-xl bg-emerald-700 px-3.5 py-1.5 text-xs font-bold text-white shadow-xs hover:bg-emerald-800 disabled:opacity-50"
                  >
                    {bulkPublishing
                      ? `Đang xuất bản (${bulkProgress?.current ?? 0}/${bulkProgress?.total ?? selectedIds.size})...`
                      : `Xuất bản hàng loạt (${selectedIds.size} câu)`}
                  </button>
                  {(canVerifyReview || canClearRights) && (
                    <button
                      type="button"
                      onClick={() => void handleBulkApprove()}
                      disabled={bulkApproving || bulkPublishing || publishing || !hasToken}
                      data-testid="qb-bulk-approve-btn"
                      className="rounded-xl bg-indigo-700 px-3.5 py-1.5 text-xs font-bold text-white shadow-xs hover:bg-indigo-800 disabled:opacity-50"
                    >
                      {bulkApproving
                        ? `Đang duyệt (${bulkProgress?.current ?? 0}/${bulkProgress?.total ?? selectedIds.size})...`
                        : `Duyệt & Mở quyền (${selectedIds.size} câu)`}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setSelectedIds(new Set())}
                    disabled={bulkPublishing}
                    data-testid="qb-bulk-clear-btn"
                    className="rounded-xl border border-indigo-200 bg-white px-3 py-1.5 text-xs font-semibold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                  >
                    Bỏ chọn
                  </button>
                </div>
              </div>
            )}

            {bulkSummary && (
              <div
                data-testid="qb-bulk-result-summary"
                className="space-y-2 rounded-2xl border border-slate-200 bg-white p-4 text-xs shadow-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-bold text-slate-900">
                    Kết quả xuất bản hàng loạt ({bulkSummary.total} câu)
                  </span>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-[11px] font-bold text-emerald-900">
                      Thành công: {bulkSummary.succeededCodes.length} câu
                    </span>
                    <span className="rounded-full bg-rose-100 px-2.5 py-0.5 text-[11px] font-bold text-rose-900">
                      Bị chặn gate: {bulkSummary.blocked.length} câu
                    </span>
                    {bulkSummary.failed.length > 0 && (
                      <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-900">
                        Lỗi khác: {bulkSummary.failed.length} câu
                      </span>
                    )}
                  </div>
                </div>
                {bulkSummary.blocked.length > 0 && (
                  <ul className="space-y-1 border-t border-slate-100 pt-2">
                    {bulkSummary.blocked.map((entry) => (
                      <li key={entry.id} className="flex flex-wrap items-center gap-1.5 text-[11px] text-rose-900">
                        <span className="font-mono font-bold">{entry.stableCode}:</span>
                        {entry.blockingCodes.map((code) => (
                          <span
                            key={`${entry.id}-${code}`}
                            className="rounded bg-rose-100 px-1.5 py-0.5 font-mono text-[10px] font-bold text-rose-900"
                          >
                            {code}
                          </span>
                        ))}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            {loadingList ? (
              <div className="rounded-2xl border border-slate-200 bg-white p-6 text-xs text-slate-600">
                Đang tải danh sách câu hỏi từ API...
              </div>
            ) : filteredItems.length === 0 ? (
              <div
                data-testid="qb-empty-state"
                className="rounded-2xl border border-slate-200 bg-white p-6 text-xs text-slate-600"
              >
                Chưa có câu hỏi phù hợp với bộ lọc hiện tại. Hãy xóa bộ lọc hoặc tạo câu hỏi mới ở{" "}
                <Link href="/studio/questions/new" className="font-bold text-indigo-700 underline">
                  Soạn câu hỏi C01
                </Link>
                .
              </div>
            ) : (
              filteredItems.map((item) => {
                const selected = selectedQuestionId === item.id;
                const checked = selectedIds.has(item.id);
                const taxTrail = item.primary_taxonomy_node_id
                  ? getTaxonomyTrail(item.primary_taxonomy_node_id, taxonomyTree)
                  : [];
                const taxNode = item.primary_taxonomy_node_id
                  ? taxonomyById.get(item.primary_taxonomy_node_id)
                  : undefined;
                return (
                  <article
                    key={item.id}
                    data-testid={`qb-card-${item.stable_code}`}
                    onClick={() => void handleSelectQuestion(item)}
                    className={`cursor-pointer rounded-2xl border bg-white p-4 shadow-xs transition ${
                      selected
                        ? "border-indigo-600 ring-2 ring-indigo-100"
                        : checked
                          ? "border-indigo-300 bg-indigo-50/20"
                          : "border-slate-200 hover:border-indigo-300"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          onClick={(e) => e.stopPropagation()}
                          className="inline-flex items-center pr-1"
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleSelectId(item.id)}
                            aria-label={`Chọn câu ${item.stable_code}`}
                            data-testid={`qb-select-checkbox-${item.stable_code}`}
                            className="h-4 w-4 cursor-pointer rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                          />
                        </span>
                        <span className="font-mono text-xs font-bold text-indigo-800">
                          {item.stable_code}
                        </span>
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-700">
                          {item.exam_framework_tags.includes("DRAG_DROP")
                            ? "Kéo thả (Điền từ / Nối bảng)"
                            : ITEM_TYPE_LABELS[item.item_type] ?? item.item_type}
                        </span>
                        {item.item_type === "SHORT_NUMERIC" && item.exam_framework_tags.includes("ALSO_ESSAY") && (
                          <span className="rounded-full bg-violet-50 px-2 py-0.5 text-[10px] font-semibold text-violet-800">
                            + Tự luận
                          </span>
                        )}
                        <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[10px] font-semibold text-blue-800">
                          {item.difficulty_level}
                        </span>
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600">
                          v{item.version_no}
                        </span>
                        {taxNode && (
                          <span
                            data-testid={`qb-card-topic-${item.stable_code}`}
                            className="inline-flex flex-wrap items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-[10px] font-semibold text-indigo-800"
                            title={taxNode.code_path}
                          >
                            {taxTrail.length > 0 ? (
                              taxTrail.map((crumb, cIdx) => (
                                <React.Fragment key={crumb.id}>
                                  {cIdx > 0 && <span className="text-indigo-400">›</span>}
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setTaxonomyNodeId(crumb.id);
                                    }}
                                    className="text-left hover:underline"
                                  >
                                    {crumb.name}
                                  </button>
                                </React.Fragment>
                              ))
                            ) : (
                              <span>
                                CĐ: {taxNode.code} · {taxNode.name}
                              </span>
                            )}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="mt-2">
                      <QuestionAxesBadges
                        publicationStatus={item.publication_status}
                        verificationStatus={item.verification_status}
                        rightsStatus={item.rights_status}
                        visibilityScope={item.visibility_scope}
                        acquisitionStatus={item.acquisition_status}
                        testId={`qb-card-axes-${item.stable_code}`}
                      />
                    </div>

                    <div className="mt-2 text-sm text-slate-900">
                      <QuestionContent text={item.stem_text || "(Chưa có nội dung dẫn)"} kind="stem" />
                    </div>

                    {item.options.length > 0 && (
                      <ul className="mt-2.5 grid gap-1.5 sm:grid-cols-2">
                        {item.options.map((opt, idx) => (
                          <li
                            key={`${item.id}-opt-${idx}`}
                            className="rounded-lg border border-slate-100 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-700"
                          >
                            <span className="mr-1 font-bold text-slate-900">
                              {opt.key ?? String.fromCharCode(65 + idx)}.
                            </span>
                            <QuestionContent text={opt.text ?? ""} kind="option" />
                          </li>
                        ))}
                      </ul>
                    )}
                  </article>
                );
              })
            )}

            {hasMore && nextCursor && (
              <div className="pt-1">
                <button
                  type="button"
                  disabled={loadingMore}
                  onClick={() => void loadQuestions(nextCursor, true)}
                  data-testid="qb-load-more-btn"
                  className="w-full rounded-xl border border-indigo-200 bg-white px-4 py-2.5 text-xs font-bold text-indigo-800 hover:bg-indigo-50 disabled:opacity-50"
                >
                  {loadingMore ? "Đang tải thêm..." : "Tải thêm câu hỏi (Cursor)"}
                </button>
              </div>
            )}
          </section>

          <aside className="lg:col-span-5" aria-label="Chi tiết câu hỏi & Phiên bản">
            <div
              ref={detailPanelRef}
              className="lg:sticky lg:top-36 lg:max-h-[calc(100vh-9.5rem)] overflow-y-auto rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
            >
              {!selectedQuestionId ? (
                <div className="text-xs text-slate-600">
                  <p className="font-bold text-slate-800">Chi tiết & Lịch sử Phiên bản</p>
                  <p className="mt-1">
                    Chọn một câu hỏi ở danh sách bên trái để kiểm tra chi tiết phiên bản và rẽ nhánh bản nháp mới.
                  </p>
                </div>
              ) : loadingDetail ? (
                <p className="text-xs text-slate-600">Đang tải chi tiết câu hỏi...</p>
              ) : detail ? (
                <div data-testid="qb-detail-panel" className="space-y-4">
                  <div className="space-y-2 border-b border-slate-100 pb-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <p className="font-mono text-sm font-extrabold text-indigo-900">
                          {detail.question.stable_code}
                        </p>
                        <p className="mt-0.5 text-[11px] text-slate-500">
                          ID: <code>{detail.question.id}</code>
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {(canVerifyReview || canClearRights) &&
                          (detail.question.verification_status !== "VERIFIED" ||
                            detail.question.rights_status === "PENDING_REVIEW") && (
                            <button
                              type="button"
                              onClick={() => void handleApproveSelected()}
                              disabled={approving || publishing || bulkPublishing || bulkApproving || !hasToken}
                              data-testid="qb-approve-btn"
                              className="rounded-xl border border-indigo-300 bg-indigo-50 px-3 py-1.5 text-xs font-bold text-indigo-800 hover:bg-indigo-100 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              {approving ? "Đang duyệt..." : "Duyệt & Mở quyền"}
                            </button>
                          )}
                        <button
                          type="button"
                          onClick={() => void handlePublishSelected()}
                          disabled={
                            publishing ||
                            approving ||
                            bulkPublishing ||
                            bulkApproving ||
                            !hasToken ||
                            (detail.question.publication_status === "PUBLISHED" &&
                              !detail.versions.some((v) => !v.is_immutable) &&
                              detail.shown_version?.is_immutable !== false)
                          }
                          data-testid="qb-publish-btn"
                          className="rounded-xl bg-emerald-700 px-3 py-1.5 text-xs font-bold text-white shadow-xs hover:bg-emerald-800 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          {publishing
                            ? "Đang xuất bản..."
                            : detail.question.publication_status === "PUBLISHED" &&
                                !detail.versions.some((v) => !v.is_immutable) &&
                                detail.shown_version?.is_immutable !== false
                              ? "Đã xuất bản"
                              : "Xuất bản (Publish)"}
                        </button>
                      </div>
                    </div>
                    <QuestionAxesBadges
                      publicationStatus={detail.question.publication_status}
                      verificationStatus={detail.question.verification_status}
                      rightsStatus={detail.question.rights_status}
                      visibilityScope={detail.question.visibility_scope}
                      acquisitionStatus={detail.question.acquisition_status}
                      testId="qb-detail-axes"
                    />
                    {detail.question.primary_taxonomy_node_id &&
                      taxonomyById.get(detail.question.primary_taxonomy_node_id) && (
                        <div
                          data-testid="qb-detail-topic"
                          className="inline-flex flex-wrap items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-[11px] font-semibold text-indigo-800"
                        >
                          <span className="text-indigo-950">Chủ đề:</span>
                          {getTaxonomyTrail(detail.question.primary_taxonomy_node_id, taxonomyTree).map(
                            (crumb, cIdx) => (
                              <React.Fragment key={crumb.id}>
                                {cIdx > 0 && <span className="text-indigo-400">›</span>}
                                <button
                                  type="button"
                                  onClick={() => setTaxonomyNodeId(crumb.id)}
                                  className="text-left hover:underline"
                                >
                                  {crumb.name}
                                </button>
                              </React.Fragment>
                            ),
                          )}
                        </div>
                      )}
                  </div>

                  {publishBlockingCodes.length > 0 && (
                    <div
                      data-testid="qb-publish-gate-blocked"
                      className="space-y-1.5 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-950"
                    >
                      <p className="font-bold">Publish Gate đã chặn xuất bản câu hỏi này:</p>
                      <ul className="space-y-1">
                        {publishBlockingCodes.map((code) => (
                          <li key={code} className="flex flex-wrap items-center gap-1.5 text-[11px]">
                            <span className="rounded bg-rose-200 px-1.5 py-0.5 font-mono text-[10px] font-bold text-rose-950">
                              {code}
                            </span>
                            <span>{formatBlockingLabel(code)}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {detail.shown_version && (
                    <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50/70 p-3">
                      <div className="flex items-center justify-between text-[11px] font-bold text-slate-700">
                        <span>Phiên bản đang xem: v{detail.shown_version.version_no}</span>
                        <span>
                          {detail.shown_version.is_immutable ? "Bất biến (Immutable)" : "Có thể chỉnh sửa"}
                        </span>
                      </div>
                      <div className="text-xs text-slate-900">
                        <QuestionContent
                          text={detail.shown_version.stem?.text ?? ""}
                          media={detail.shown_version.stem?.media}
                          kind="stem"
                        />
                        {(() => {
                          const dd = resolveDragDropSpec(detail.shown_version?.stem);
                          return dd ? (
                            <DragDropQuestionWidget
                              spec={dd}
                              questionKey={`${detail.question.id}-${detail.shown_version!.id}`}
                            />
                          ) : null;
                        })()}
                      </div>
                      {detail.shown_version.options.length > 0 && (
                        <ul className="mt-2 grid gap-1 sm:grid-cols-2">
                          {detail.shown_version.options.map((opt, idx) => (
                            <li
                              key={`${detail.shown_version!.id}-opt-${idx}`}
                              className="rounded border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-700"
                            >
                              <span className="mr-1 font-bold text-slate-900">
                                {opt.key ?? String.fromCharCode(65 + idx)}.
                              </span>
                              <QuestionContent text={opt.text ?? ""} kind="option" />
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}

                  <div>
                    <h2 className="text-xs font-extrabold uppercase tracking-wide text-slate-700">
                      Lịch sử phiên bản ({detail.versions.length})
                    </h2>
                    <ul className="mt-2 space-y-1.5">
                      {detail.versions.map((ver) => (
                        <li
                          key={ver.id}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-100 bg-slate-50 px-2.5 py-1.5 text-[11px]"
                        >
                          <div>
                            <span className="font-bold text-slate-900">v{ver.version_no}</span>
                            {ver.is_current && (
                              <span className="ml-1.5 rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-bold text-indigo-800">
                                Hiện hành
                              </span>
                            )}
                            <span className="ml-2 text-slate-600">{ver.change_reason}</span>
                          </div>
                          <span className="text-[10px] text-slate-500">
                            {ver.is_immutable ? "Khoá" : "Nháp"}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>

                  <form onSubmit={handleCreateVersionFork} className="space-y-2.5 border-t border-slate-100 pt-3">
                    <h3 className="text-xs font-extrabold text-slate-900">
                      Tạo phiên bản nháp mới (Fork Version)
                    </h3>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold text-slate-700">
                        Lý do cập nhật
                      </label>
                      <input
                        type="text"
                        value={forkReason}
                        onChange={(e) => setForkReason(e.target.value)}
                        data-testid="qb-fork-reason-input"
                        className="w-full rounded-xl border border-slate-300 px-3 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold text-slate-700">
                        Nội dung câu mới (hỗ trợ LaTeX $...$)
                      </label>
                      <textarea
                        rows={3}
                        value={forkStemText}
                        onChange={(e) => setForkStemText(e.target.value)}
                        data-testid="qb-fork-stem-input"
                        className="w-full rounded-xl border border-slate-300 px-3 py-2 text-xs"
                      />
                    </div>
                    <button
                      type="submit"
                      disabled={forking || !hasToken}
                      data-testid="qb-fork-submit-btn"
                      className="rounded-xl bg-indigo-700 px-3.5 py-2 text-xs font-bold text-white hover:bg-indigo-800 disabled:opacity-50"
                    >
                      {forking ? "Đang tạo phiên bản..." : "Tạo phiên bản nháp mới"}
                    </button>
                  </form>
                </div>
              ) : null}
            </div>
          </aside>
        </div>
          </>
        )}
      </main>
    </div>
  );
}
