"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import React, { useEffect, useState } from "react";

const SkillTreeGraph = dynamic(
  () => import("./SkillTreeGraph").then((m) => m.SkillTreeGraph),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-[460px] items-center justify-center rounded-2xl border border-slate-700/80 bg-[#0b1120] text-xs text-slate-400">
        Đang khởi tạo bản đồ cây kỹ năng DAG...
      </div>
    ),
  },
);
import { SafeKatexText } from "@/components/workspace/SafeKatexText";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import {
  EmptyState,
  ErrorBoundary,
  LoadingSkeleton,
} from "@/components/workspace/WorkspaceStateViews";
import { hasAuthToken } from "@/lib/auth-client";
import type { UserTier } from "@/lib/ui-state-machine";
import { shouldHydrateLive, shouldSyncLiveEntity, workspaceCall } from "@/lib/workspace-api";
import { resolveMasteryIndicator } from "@/lib/workspace1-study-hub";
import { H2EduHeader } from "./H2EduHeader";
import { DEFAULT_LEARNING_PATH, type LearningPathTaskItem } from "./types";

export interface LearningPathShellProps {
  initialTasks?: readonly LearningPathTaskItem[];
  initialUserTier?: UserTier;
  isLoading?: boolean;
  errorCode?: string | null;
  fetchFn?: typeof fetch;
  apiBase?: string;
}

interface BackendPlanTaskDto {
  id: string;
  taxonomy_node_id?: string;
  task_type: string;
  rationale_text: string;
  sequence_order: number;
  status: string;
}

function mapBackendPlanTasks(apiTasks: readonly BackendPlanTaskDto[]): LearningPathTaskItem[] {
  return apiTasks.map((t, idx) => ({
    id: t.id,
    order: t.sequence_order ?? idx + 1,
    targetSlug: "cong-thuc-bayes",
    targetTitle: `Nhiệm vụ #${t.sequence_order ?? idx + 1} (${t.task_type})`,
    nodeCode: t.taxonomy_node_id ? t.taxonomy_node_id.slice(0, 8) : `NODE-${idx + 1}`,
    teacherAssigned: t.task_type === "TEACHER_ASSIGNED",
    isPrerequisiteRemediation: t.task_type === "PREREQUISITE_REVIEW",
    rationaleText: t.rationale_text,
    dueDateLabel: t.status === "COMPLETED" ? "Hoàn thành" : "Đang học",
    mastery: { masteryRatio: 0.65, answeredCount: 10, standardError: 0.12 },
  }));
}

export function LearningPathShell({
  initialTasks = DEFAULT_LEARNING_PATH,
  initialUserTier = "FREE",
  isLoading = false,
  errorCode = null,
  fetchFn,
  apiBase = "",
}: LearningPathShellProps) {
  const [userTier, setUserTier] = useState<UserTier>(initialUserTier);
  const [tasks, setTasks] = useState<readonly LearningPathTaskItem[]>(initialTasks);
  const [viewMode, setViewMode] = useState<"list" | "graph">("list");
  const [activePlanId, setActivePlanId] = useState<string | null>(null);
  const [recalculatedNotice, setRecalculatedNotice] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [apiErrorStatus, setApiErrorStatus] = useState<number | null>(null);

  useEffect(() => {
    if (!shouldHydrateLive({ hasInitialData: initialTasks !== DEFAULT_LEARNING_PATH, apiBase })) {
      return;
    }
    let active = true;
    void workspaceCall<Array<{ id: string; tasks?: BackendPlanTaskDto[] }>>({
      url: "/api/v1/learning-plans",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((result) => {
      if (!active) return;
      if (!result.ok) {
        if (result.status !== 404) {
          setApiError(result.error);
          setApiErrorStatus(result.status);
        }
        return;
      }
      const plan = Array.isArray(result.data) ? result.data[0] : null;
      if (!plan) return;
      setActivePlanId(plan.id);
      if (Array.isArray(plan.tasks) && plan.tasks.length > 0) {
        setTasks(mapBackendPlanTasks(plan.tasks));
      }
    });
    return () => {
      active = false;
    };
  }, [apiBase, fetchFn, initialTasks]);

  const handleRecalculate = async () => {
    setApiError(null);
    setApiErrorStatus(null);
    if (shouldSyncLiveEntity({ fetchFn, apiBase, entityIds: [activePlanId] })) {
      const targetPlanId = activePlanId ?? "active";
      const result = await workspaceCall<{ tasks?: BackendPlanTaskDto[] }>({
        url: `/api/v1/learning-plans/${encodeURIComponent(targetPlanId)}/recalculate`,
        method: "POST",
        json: {},
        fetchFn,
        apiBase,
      });
      if (!result.ok) {
        setApiError(result.error);
        setApiErrorStatus(result.status);
        return;
      }
      if (result.data?.tasks && result.data.tasks.length > 0) {
        setTasks(mapBackendPlanTasks(result.data.tasks));
      }
    } else {
      setTasks((prev) => {
        const teacherTasks = prev.filter((t) => t.teacherAssigned);
        const adaptiveTasks = prev.filter((t) => !t.teacherAssigned);
        return [...adaptiveTasks, ...teacherTasks];
      });
    }
    setRecalculatedNotice(
      "Đã tính toán lại lộ trình theo cây tiên quyết Knowledge Graph (bảo toàn 100% bài tập bắt buộc của Giáo viên).",
    );
  };

  return (
    <ErrorBoundary errorCode={errorCode}>
      <div className="min-h-screen bg-[var(--bg-graph-dark)] text-slate-100">
        <H2EduHeader activeRoute="lo-trinh" userTier={userTier} onTierChange={setUserTier} />

        {isLoading ? (
          <LoadingSkeleton title="Đang tải lộ trình học tập H2Edu..." />
        ) : tasks.length === 0 ? (
          <EmptyState
            title="Chưa có nhiệm vụ trong lộ trình học"
            description="Hãy hoàn thành một bài kiểm tra chẩn đoán hoặc luyện tập để H2Edu xây dựng lộ trình cá nhân hóa."
          />
        ) : (
          <main data-testid="learning-path-main" className="mx-auto max-w-5xl space-y-6 px-4 py-6">
            <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-700/70 bg-slate-900/85 p-6 shadow-lg backdrop-blur-xs">
              <div>
                <div className="text-xs font-bold uppercase tracking-wider text-teal-400">
                  D02 · Lộ trình học tập cá nhân hóa theo Knowledge Graph
                </div>
                <h1 className="mt-1 text-2xl font-extrabold text-white">
                  Kế hoạch lấp lỗ hổng tiên quyết &amp; Bài tập lớp
                </h1>
                <p className="mt-1 text-sm text-slate-300">
                  Mọi nhiệm vụ gợi ý đều kèm giải thích minh bạch (rationale_text) và không ghi đè bài tập bắt buộc của Giáo viên.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-testid="toggle-dag-view-btn"
                  onClick={() => setViewMode((m) => (m === "list" ? "graph" : "list"))}
                  className="rounded-xl border border-slate-600 bg-slate-800 px-3.5 py-2.5 text-xs font-bold text-slate-100 transition hover:bg-slate-700"
                >
                  {viewMode === "list" ? "Xem Sơ đồ Cây DAG" : "Xem Danh sách"}
                </button>
                <button
                  type="button"
                  data-testid="recalculate-plan-btn"
                  onClick={handleRecalculate}
                  className="rounded-xl bg-teal-600 px-4 py-2.5 text-xs font-bold text-white shadow-xs transition hover:bg-teal-500"
                >
                  Cập nhật lại lộ trình
                </button>
              </div>
            </div>

            {apiError && (
              <WorkspaceApiAlert
                message={apiError}
                status={apiErrorStatus}
                onDismiss={() => setApiError(null)}
              />
            )}

            {recalculatedNotice && (
              <div
                role="status"
                data-testid="recalculate-notice"
                className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-semibold text-emerald-900"
              >
                {recalculatedNotice}
              </div>
            )}

            {viewMode === "graph" ? (
              <SkillTreeGraph
                tasks={tasks}
                onSelectTask={(slug) => {
                  if (typeof window !== "undefined") {
                    window.location.assign(`/hoc-lieu/${encodeURIComponent(slug)}`);
                  }
                }}
              />
            ) : (
              <ol className="space-y-4">
              {tasks.map((task) => {
                const mastery = resolveMasteryIndicator({
                  masteryRatio: task.mastery.masteryRatio,
                  answeredCount: task.mastery.answeredCount,
                  standardError: task.mastery.standardError,
                });

                return (
                  <li
                    key={task.id}
                    data-testid={`learning-path-task-${task.id}`}
                    className={`rounded-2xl border bg-slate-900/90 p-5 shadow-md transition hover:bg-slate-900 ${
                      mastery.color === "GREEN"
                        ? "border-emerald-500/40"
                        : mastery.color === "YELLOW"
                          ? "border-amber-500/40"
                          : mastery.color === "RED"
                            ? "border-rose-500/40"
                            : "border-slate-700/80"
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded-md bg-slate-800 px-2 py-0.5 font-mono text-[11px] font-bold text-slate-200">
                            #{task.order} · {task.nodeCode}
                          </span>
                          {task.isPrerequisiteRemediation && (
                            <span className="rounded-full bg-rose-500/20 px-2.5 py-0.5 text-[11px] font-bold text-rose-300">
                              Ôn nút tiên quyết ({task.prerequisiteOfTitle})
                            </span>
                          )}
                          {task.teacherAssigned && (
                            <span
                              data-testid={`teacher-locked-${task.id}`}
                              className="rounded-full bg-indigo-500/25 px-2.5 py-0.5 text-[11px] font-bold text-indigo-200"
                            >
                              Bài tập bắt buộc của GV (Không ghi đè)
                            </span>
                          )}
                          {task.dueDateLabel && (
                            <span className="text-xs font-semibold text-amber-300">
                              {task.dueDateLabel}
                            </span>
                          )}
                        </div>
                        <h2 className="text-base font-bold text-white">
                          <SafeKatexText text={task.targetTitle} />
                        </h2>
                      </div>

                      <div className="flex items-center gap-3">
                        <span
                          className={`rounded-full px-2.5 py-1 text-xs font-bold ${
                            mastery.color === "GREEN"
                              ? "bg-emerald-500/20 text-emerald-300"
                              : mastery.color === "YELLOW"
                                ? "bg-amber-500/20 text-amber-300"
                                : mastery.color === "RED"
                                  ? "bg-rose-500/20 text-rose-300"
                                  : "bg-slate-800 text-slate-300"
                          }`}
                        >
                          {mastery.label}
                        </span>
                        <Link
                          href={`/hoc-lieu/${task.targetSlug}`}
                          className="rounded-lg border border-teal-500/40 bg-teal-500/15 px-3 py-1.5 text-xs font-bold text-teal-300 hover:bg-teal-500/25"
                        >
                          Học ngay &rarr;
                        </Link>
                      </div>
                    </div>

                    <div
                      data-testid={`task-rationale-${task.id}`}
                      className="mt-3 rounded-xl border border-slate-800 bg-slate-950/70 px-3.5 py-2.5 text-xs text-slate-300"
                    >
                      <span className="font-bold text-slate-100">Lý do gợi ý (Rationale): </span>
                      <SafeKatexText text={task.rationaleText} />
                    </div>
                  </li>
                );
              })}
            </ol>
            )}
          </main>
        )}
      </div>
    </ErrorBoundary>
  );
}
