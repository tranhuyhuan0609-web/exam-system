"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import { AuthStatusBadge } from "@/components/auth/AuthStatusBadge";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { getProblemReason } from "@/lib/auth-client";
import { isUuid, shouldHydrateLive, workspaceCall } from "@/lib/workspace-api";

export interface ResultBreakdownBar {
  readonly code: string;
  readonly label: string;
  readonly correct: number;
  readonly total: number;
  readonly percent: number;
  readonly weak: boolean;
  readonly slug?: string;
}

export interface EssayRubricItem {
  readonly questionLabel: string;
  readonly status: string;
  readonly earnedPoints: number | null;
  readonly maxPoints: number | null;
  readonly rubricFeedback: string | null;
  readonly referenceSolution: string | null;
  readonly gradedByAi: boolean;
}

export interface ExamResultReportData {
  readonly attemptId: string;
  readonly examTitle: string;
  readonly scoreOutOf10: number | null;
  readonly maxScore?: number | null;
  readonly rankLabel: string;
  readonly timeSpentLabel: string;
  readonly timeAllowedLabel: string;
  readonly secondsPerQuestionLabel: string;
  readonly accuracyPct: number;
  readonly counts: {
    readonly correct: number;
    readonly partial: number;
    readonly wrong: number;
    readonly unanswered: number;
  };
  readonly byDifficulty: readonly ResultBreakdownBar[];
  readonly byTopic: readonly ResultBreakdownBar[];
  readonly essayItems?: readonly EssayRubricItem[];
  readonly pendingEssayCount?: number;
  readonly releaseBlocked?: boolean;
  readonly pendingNote?: string | null;
  readonly isPendingGrade?: boolean;
}

export function createDemoExamResultReport(attemptId: string): ExamResultReportData {
  return {
    attemptId,
    examTitle: "Đề Thi Thử THPTQG 2025 · Toán 12 (Xác suất Bayes & Đạo hàm)",
    scoreOutOf10: 7.75,
    rankLabel: "Khá Tốt",
    timeSpentLabel: "34 phút 12 giây",
    timeAllowedLabel: "90 phút",
    secondsPerQuestionLabel: "1 phút 33 giây",
    accuracyPct: 77,
    counts: {
      correct: 17,
      partial: 1,
      wrong: 3,
      unanswered: 1,
    },
    byDifficulty: [
      { code: "NB", label: "Nhận biết", correct: 6, total: 6, percent: 100, weak: false },
      { code: "TH", label: "Thông hiểu", correct: 6, total: 7, percent: 86, weak: false },
      { code: "VD", label: "Vận dụng", correct: 4, total: 6, percent: 67, weak: false },
      { code: "VDC", label: "Vận dụng cao", correct: 1, total: 3, percent: 33, weak: true },
    ],
    byTopic: [
      {
        code: "TOAN12_HAM_SO",
        label: "Ứng dụng Đạo hàm & Cực trị",
        correct: 8,
        total: 9,
        percent: 89,
        weak: false,
        slug: "cong-thuc-bayes",
      },
      {
        code: "TOAN12_MU_LOG",
        label: "Hàm số Mũ & Logarit",
        correct: 6,
        total: 7,
        percent: 86,
        weak: false,
        slug: "cong-thuc-bayes",
      },
      {
        code: "TOAN12_BAYES",
        label: "Xác suất có điều kiện & Công thức Bayes",
        correct: 3,
        total: 7,
        percent: 43,
        weak: true,
        slug: "cong-thuc-bayes",
      },
    ],
  };
}

function getFeedbackBanner(score: number | null) {
  if (score === null) {
    return {
      icon: "⏳",
      heading: "Hệ thống đang hoàn tất chấm điểm bài làm của bạn",
      toneClass: "border-blue-200 bg-blue-50 text-blue-950",
    };
  }
  if (score >= 8.5) {
    return {
      icon: "🏆",
      heading: "Xuất sắc! Bạn đã hoàn thành bài thi với kết quả ấn tượng!",
      toneClass: "border-emerald-200 bg-emerald-50 text-emerald-950",
    };
  }
  if (score >= 6.5) {
    return {
      icon: "👏",
      heading: "Kết quả khá tốt! Hãy củng cố thêm các chuyên đề dưới 50% bên dưới.",
      toneClass: "border-blue-200 bg-blue-50 text-blue-950",
    };
  }
  if (score >= 5.0) {
    return {
      icon: "👍",
      heading: "Đạt yêu cầu! Ôn lại phần lý thuyết trọng tâm để bứt phá điểm cao hơn.",
      toneClass: "border-amber-200 bg-amber-50 text-amber-950",
    };
  }
  return {
    icon: "💪",
    heading: "Đừng nản lòng! Xem ngay các chuyên đề yếu bên dưới để luyện tập khắc phục.",
    toneClass: "border-rose-200 bg-rose-50 text-rose-950",
  };
}

function buildDifficultyBreakdown(
  items: readonly { is_correct?: boolean | null; difficulty_level?: string }[],
): ResultBreakdownBar[] {
  const levels: ReadonlyArray<{ code: string; label: string }> = [
    { code: "NB", label: "Nhận biết" },
    { code: "TH", label: "Thông hiểu" },
    { code: "VD", label: "Vận dụng" },
    { code: "VDC", label: "Vận dụng cao" },
  ];
  const counts = new Map<string, { correct: number; total: number }>();
  for (const item of items) {
    const code = String(item.difficulty_level ?? "").trim().toUpperCase();
    if (!code) continue;
    const prev = counts.get(code) ?? { correct: 0, total: 0 };
    counts.set(code, {
      correct: prev.correct + (item.is_correct === true ? 1 : 0),
      total: prev.total + 1,
    });
  }
  const bars: ResultBreakdownBar[] = [];
  for (const lvl of levels) {
    const stat = counts.get(lvl.code);
    if (!stat || stat.total === 0) continue;
    const percent = Math.round((stat.correct / stat.total) * 100);
    bars.push({
      code: lvl.code,
      label: lvl.label,
      correct: stat.correct,
      total: stat.total,
      percent,
      weak: percent < 50,
    });
  }
  return bars;
}

export interface ExamResultReportShellProps {
  readonly attemptId: string;
  readonly initialReport?: ExamResultReportData;
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
}

export function ExamResultReportShell({
  attemptId,
  initialReport,
  fetchFn,
  apiBase = "",
}: ExamResultReportShellProps) {
  const [report, setReport] = useState<ExamResultReportData>(
    () => initialReport ?? createDemoExamResultReport(attemptId),
  );
  const [practiceLoadingTopic, setPracticeLoadingTopic] = useState<string | null>(null);
  const [practiceFeedback, setPracticeFeedback] = useState<string | null>(null);

  useEffect(() => {
    if (!shouldHydrateLive({ hasInitialData: Boolean(initialReport), apiBase, entityIds: [attemptId] })) {
      return;
    }
    let active = true;
    void (async () => {
      const [paperRes, gradeRes] = await Promise.all([
        workspaceCall<{ title?: string; duration_seconds?: number; items?: readonly unknown[] }>({
          url: `/api/v1/attempts/${encodeURIComponent(attemptId)}/paper`,
          method: "GET",
          fetchFn,
          apiBase,
          redirectOn401: false,
        }),
        workspaceCall<{
          total_score?: number | string;
          max_score?: number | string;
          pending_essay_count?: number;
          visible_because?: string;
          section_breakdown?: Record<string, { score?: number; max_points?: number }>;
          items?: readonly {
            is_correct?: boolean | null;
            points?: number;
            max_points?: number;
            earned_points?: number | null;
            status?: string;
            item_type?: string;
            rubric_feedback?: string | null;
            reference_solution?: string | null;
            graded_by_ai?: boolean;
            difficulty_level?: string;
          }[];
          released_at?: string | null;
        }>({
          url: `/api/v1/attempts/${encodeURIComponent(attemptId)}/grade`,
          method: "GET",
          fetchFn,
          apiBase,
          redirectOn401: false,
        }),
      ]);

      if (!active) return;

      const paperData = paperRes.ok ? paperRes.data : undefined;
      const totalQ = Array.isArray(paperData?.items) ? paperData.items.length : 0;

      if (gradeRes.ok && gradeRes.data) {
        const numericScore =
          gradeRes.data.total_score !== undefined ? Number(gradeRes.data.total_score) : null;
        const numericMax =
          gradeRes.data.max_score !== undefined ? Number(gradeRes.data.max_score) : null;
        const gradedItems = Array.isArray(gradeRes.data.items) ? gradeRes.data.items : [];
        const correct = gradedItems.filter((i) => i.is_correct === true).length;
        const wrong = gradedItems.filter((i) => i.is_correct === false).length;
        const unanswered = Math.max(0, (totalQ || gradedItems.length) - correct - wrong);
        const denom = totalQ || gradedItems.length || 1;
        const accuracyPct = Math.round((correct / denom) * 100);
        const liveDiffBars = buildDifficultyBreakdown(gradedItems);
        const essayItems: EssayRubricItem[] = gradedItems
          .map((item, idx) => ({ item, idx }))
          .filter(
            ({ item }) =>
              item.item_type === "ESSAY" ||
              item.status === "REQUIRES_RUBRIC_GRADING" ||
              item.status === "REQUIRES_MANUAL_GRADING" ||
              typeof item.rubric_feedback === "string" ||
              typeof item.reference_solution === "string",
          )
          .map(({ item, idx }) => ({
            questionLabel: `Câu tự luận #${idx + 1}`,
            status: item.status ?? (item.graded_by_ai ? "RUBRIC_AI" : "GRADED"),
            earnedPoints:
              typeof item.earned_points === "number"
                ? item.earned_points
                : typeof item.points === "number"
                  ? item.points
                  : null,
            maxPoints: typeof item.max_points === "number" ? item.max_points : null,
            rubricFeedback: item.rubric_feedback ?? null,
            referenceSolution: item.reference_solution ?? null,
            gradedByAi: Boolean(item.graded_by_ai),
          }));
        const pendingEssays =
          typeof gradeRes.data.pending_essay_count === "number" ? gradeRes.data.pending_essay_count : 0;
        const scoreRatio =
          numericScore !== null && numericMax && numericMax > 0 ? (numericScore / numericMax) * 10 : numericScore;
        const timeAllowedLabel =
          typeof paperData?.duration_seconds === "number" && paperData.duration_seconds > 0
            ? `${Math.round(paperData.duration_seconds / 60)} phút`
            : "Theo đề thi";
        setReport((prev) => ({
          ...prev,
          examTitle: paperData?.title || "Báo cáo Kết quả Bài thi",
          timeSpentLabel: "Đã nộp bài",
          timeAllowedLabel,
          secondsPerQuestionLabel: "--",
          scoreOutOf10: Number.isFinite(numericScore) ? numericScore : prev.scoreOutOf10,
          maxScore: numericMax && Number.isFinite(numericMax) ? numericMax : 10,
          rankLabel:
            scoreRatio !== null && scoreRatio >= 8
              ? "Giỏi"
              : scoreRatio !== null && scoreRatio >= 6.5
                ? "Khá"
                : "Đạt yêu cầu",
          accuracyPct,
          counts: { correct, partial: pendingEssays, wrong, unanswered },
          byDifficulty: liveDiffBars,
          byTopic: [],
          ...(essayItems.length > 0 ? { essayItems } : {}),
          pendingEssayCount: pendingEssays,
          releaseBlocked: false,
          pendingNote:
            pendingEssays > 0
              ? `Còn ${pendingEssays} câu tự luận đang chờ AI / Giáo viên hoàn tất chấm điểm rubric.`
              : null,
          isPendingGrade: pendingEssays > 0,
        }));
      } else if (!gradeRes.ok) {
        const reason = getProblemReason(gradeRes.problem);
        const isNotReleased = reason === "GRADE_NOT_RELEASED" || gradeRes.status === 409;
        const timeAllowedLabel =
          typeof paperData?.duration_seconds === "number" && paperData.duration_seconds > 0
            ? `${Math.round(paperData.duration_seconds / 60)} phút`
            : "Theo đề thi";
        setReport((prev) => ({
          ...prev,
          examTitle: paperData?.title || "Báo cáo Kết quả Bài thi",
          timeSpentLabel: "Đã nộp bài",
          timeAllowedLabel,
          secondsPerQuestionLabel: "--",
          scoreOutOf10: null,
          maxScore: 10,
          rankLabel: isNotReleased ? "Chờ công bố" : "Đang chấm",
          accuracyPct: 0,
          counts: { correct: 0, partial: 0, wrong: 0, unanswered: totalQ },
          byDifficulty: [],
          byTopic: [],
          releaseBlocked: isNotReleased,
          pendingNote: isNotReleased
            ? "Giáo viên chưa công bố điểm bài thi này (GRADE_NOT_RELEASED). Kết quả sẽ tự hiện ngay khi giáo viên công bố."
            : "Bài thi đã ghi nhận trạng thái nộp. Hệ thống đang hoàn tất chấm điểm.",
          isPendingGrade: true,
        }));
      }
    })();
    return () => {
      active = false;
    };
  }, [apiBase, attemptId, fetchFn, initialReport]);

  const feedback = getFeedbackBanner(report.scoreOutOf10);
  const weakTopics = report.byTopic.filter((t) => t.weak);

  const handlePracticeWeakTopic = async (topic: ResultBreakdownBar) => {
    setPracticeLoadingTopic(topic.code);
    setPracticeFeedback(null);
    if (isUuid(topic.code)) {
      const res = await workspaceCall<{ id?: string }>({
        url: "/api/v1/practice-sessions",
        method: "POST",
        // the backend's practice modes are LESSON_EMBED | TOPIC_DRILL | REMEDIATION_DRILL (any other is a 422)
        json: { mode: "REMEDIATION_DRILL", question_version_ids: [topic.code], immediate_feedback: true },
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      setPracticeLoadingTopic(null);
      if (res.ok) {
        setPracticeFeedback(`Đã tạo phiên luyện tập chuyên đề "${topic.label}".`);
        if (res.data?.id && typeof window !== "undefined") {
          window.location.assign(`/luyen-de/${encodeURIComponent(res.data.id)}`);
        }
        return;
      }
    }
    setPracticeLoadingTopic(null);
    if (typeof window !== "undefined") {
      window.location.assign(`/hoc-lieu/${topic.slug ?? "cong-thuc-bayes"}`);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5">
            <img
              src="/img/logo_transparent_128.png"
              alt="H2Edu Logo"
              className="h-9 w-9 rounded-xl object-contain"
            />
            <div>
              <div className="text-base font-extrabold text-slate-900">H2Edu · Báo cáo Kết quả</div>
              <p className="text-[11px] text-slate-500">Phân tích điểm số, độ khó &amp; chuyên đề yếu</p>
            </div>
          </Link>
          <AuthStatusBadge />
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6">
        <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-xs text-slate-500">
          <Link href="/" className="font-semibold text-blue-700 hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <Link href={`/phong-thi/${attemptId}`} className="hover:underline">
            Phòng thi
          </Link>
          <span>/</span>
          <span className="font-semibold text-slate-800">Báo cáo kết quả</span>
        </nav>

        {/* 1. Hero Score Ring + 4 Metric Cards (from V1 result.html) */}
        <section
          data-testid="exam-result-hero"
          className="rounded-3xl border border-slate-200 bg-white p-6 shadow-xs"
        >
          <div className={`flex items-center gap-3 rounded-2xl border px-4 py-3 ${feedback.toneClass}`}>
            <span className="text-2xl">{feedback.icon}</span>
            <div>
              <h2 className="text-sm font-extrabold sm:text-base">{feedback.heading}</h2>
              <p className="text-xs opacity-85">
                Báo cáo phân tích theo ma trận độ khó THPTQG 2025 và phát hiện chuyên đề dưới 50%.
              </p>
            </div>
          </div>

          {(report.isPendingGrade || report.releaseBlocked) && (
            <div
              data-testid={report.releaseBlocked ? "result-grade-not-released-banner" : "result-pending-grade-note"}
              className={`mt-3 rounded-xl border px-4 py-2.5 text-xs font-semibold ${
                report.releaseBlocked
                  ? "border-amber-300 bg-amber-50 text-amber-950"
                  : "border-blue-200 bg-blue-50 text-blue-900"
              }`}
            >
              {report.pendingNote ||
                "Bài thi đã ghi nhận trạng thái nộp trên máy chủ. Điểm chính thức hiển thị ngay khi giáo viên / worker công bố kết quả."}
            </div>
          )}

          <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-12">
            {/* Score Circle */}
            <div className="flex flex-col items-center justify-center rounded-2xl border border-slate-200 bg-slate-50 p-6 lg:col-span-4">
              <div className="flex h-36 w-36 flex-col items-center justify-center rounded-full border-8 border-blue-600 bg-white shadow-sm">
                <span data-testid="result-score-value" className="text-4xl font-extrabold text-slate-900">
                  {report.scoreOutOf10 !== null ? report.scoreOutOf10 : "--"}
                </span>
                <span className="text-xs font-semibold text-slate-500">
                  / {report.maxScore ?? 10} điểm
                </span>
              </div>
              <span className="mt-3 rounded-full bg-amber-100 px-3 py-1 text-xs font-extrabold text-amber-900">
                ⭐ {report.rankLabel}
              </span>
            </div>

            {/* 4 Metric Cards */}
            <div className="flex flex-col justify-between gap-4 lg:col-span-8">
              <h1 className="text-xl font-extrabold text-slate-900">{report.examTitle}</h1>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="text-[11px] font-semibold text-slate-500">⏱️ Thời gian làm bài</div>
                  <div className="mt-1 text-base font-extrabold text-slate-900">{report.timeSpentLabel}</div>
                  <div className="text-[11px] text-slate-500">Quy định: {report.timeAllowedLabel}</div>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="text-[11px] font-semibold text-slate-500">⚡ Tốc độ trung bình</div>
                  <div className="mt-1 text-base font-extrabold text-slate-900">
                    {report.secondsPerQuestionLabel} / câu
                  </div>
                  <div className="text-[11px] text-slate-500">Phản xạ xử lý câu hỏi</div>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="text-[11px] font-semibold text-slate-500">🎯 Độ chính xác</div>
                  <div className="mt-1 text-base font-extrabold text-emerald-700">{report.accuracyPct}%</div>
                  <div className="text-[11px] text-slate-500">
                    {report.counts.correct} /{" "}
                    {report.counts.correct +
                      report.counts.partial +
                      report.counts.wrong +
                      report.counts.unanswered}{" "}
                    câu đúng hoàn toàn
                  </div>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="text-[11px] font-semibold text-slate-500">📊 Chi tiết câu</div>
                  <div className="mt-1.5 flex flex-wrap gap-1.5 text-xs font-bold">
                    <span className="rounded bg-emerald-100 px-2 py-0.5 text-emerald-800">
                      ✓ {report.counts.correct}
                    </span>
                    <span className="rounded bg-amber-100 px-2 py-0.5 text-amber-800">
                      ~ {report.counts.partial}
                    </span>
                    <span className="rounded bg-rose-100 px-2 py-0.5 text-rose-800">
                      ✗ {report.counts.wrong}
                    </span>
                    <span className="rounded bg-slate-200 px-2 py-0.5 text-slate-700">
                      ○ {report.counts.unanswered}
                    </span>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap gap-2.5">
                <Link
                  href="/so-tay-cau-sai"
                  data-testid="result-error-notebook-link"
                  className="rounded-xl bg-blue-700 px-4 py-2 text-xs font-extrabold text-white shadow-xs hover:bg-blue-800"
                >
                  📖 Mở Sổ tay câu sai &amp; Lời giải →
                </Link>
                <Link
                  href="/lo-trinh"
                  className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-bold text-slate-800 hover:bg-slate-50"
                >
                  🎯 Xem Lộ trình ôn tập
                </Link>
                <Link
                  href="/"
                  className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100"
                >
                  🏠 Chọn đề khác
                </Link>
              </div>
            </div>
          </div>
        </section>

        {/* 2. Two-column Horizontal Analytics (Bloom Levels & Topics < 50% warning) */}
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
            <h3 className="text-base font-extrabold text-slate-900">📈 Ma trận mức độ nhận thức</h3>
            <p className="mt-0.5 text-xs text-slate-500">
              Tỉ lệ làm đúng theo 4 mức độ tư duy THPTQG 2025.
            </p>
            <div className="mt-4 space-y-3">
              {report.byDifficulty.length === 0 ? (
                <p className="rounded-xl border border-dashed border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-500">
                  Bài thi hiện chưa có dữ liệu phân loại mức độ nhận thức theo từng câu.
                </p>
              ) : (
                report.byDifficulty.map((row) => (
                  <div key={row.code}>
                    <div className="flex items-center justify-between text-xs font-semibold">
                      <span className="text-slate-800">
                        {row.weak && "⚠️ "}
                        {row.label}
                      </span>
                      <span className="text-slate-600">
                        <strong>{row.correct}</strong>/{row.total} ({row.percent}%)
                      </span>
                    </div>
                    <div className="mt-1 h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
                      <div
                        className={`h-full rounded-full ${
                          row.weak ? "bg-rose-500" : row.percent >= 80 ? "bg-emerald-500" : "bg-blue-600"
                        }`}
                        style={{ width: `${Math.min(100, Math.max(0, row.percent))}%` }}
                      />
                    </div>
                  </div>
                ))
              )}
            </div>
            <div className="mt-4 rounded-xl bg-slate-50 px-3 py-2.5 text-xs text-slate-700">
              💡 <strong>Mẹo:</strong> Đảm bảo đạt trên 80% ở mức Nhận biết &amp; Thông hiểu trước khi tập trung vào
              Vận dụng cao.
            </div>
          </section>

          <section
            data-testid="result-topic-analysis"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
          >
            <h3 className="text-base font-extrabold text-slate-900">🧠 Phân tích theo chuyên đề</h3>
            <p className="mt-0.5 text-xs text-slate-500">
              Tự động cảnh báo chuyên đề dưới 50% để luyện bù ngay bằng 1 chạm.
            </p>

            {weakTopics.length > 0 && (
              <div
                data-testid="weak-topic-alert"
                className="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-950"
              >
                ⚠️ Phát hiện <strong>{weakTopics.length} chuyên đề yếu</strong> (&lt; 50%):{" "}
                {weakTopics.map((w) => w.label).join(", ")}.
              </div>
            )}

            {practiceFeedback && (
              <div className="mt-3 rounded-xl bg-emerald-50 px-3 py-2 text-xs font-semibold text-emerald-900">
                {practiceFeedback}
              </div>
            )}

            <div className="mt-4 space-y-3.5">
              {report.byTopic.length === 0 ? (
                <p className="rounded-xl border border-dashed border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-500">
                  Các câu trong đề thi hiện chưa gắn chuyên đề cụ thể để tổng hợp tỉ lệ theo chuyên đề.
                </p>
              ) : (
                report.byTopic.map((row) => (
                  <div key={row.code} className="space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold">
                      <span className={row.weak ? "font-bold text-rose-800" : "text-slate-800"}>
                        {row.weak ? "⚠️ " : ""}
                        {row.label}
                      </span>
                      <div className="flex items-center gap-2">
                        <span className="text-slate-600">
                          <strong>{row.correct}</strong>/{row.total} ({row.percent}%)
                        </span>
                        {row.weak && (
                          <button
                            type="button"
                            disabled={practiceLoadingTopic === row.code}
                            data-testid={`practice-weak-topic-btn-${row.code}`}
                            onClick={() => void handlePracticeWeakTopic(row)}
                            className="rounded-lg bg-rose-700 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-rose-800 disabled:opacity-50"
                          >
                            {practiceLoadingTopic === row.code ? "Đang mở..." : "Luyện chuyên đề này →"}
                          </button>
                        )}
                      </div>
                    </div>
                    <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
                      <div
                        className={`h-full rounded-full ${
                          row.weak ? "bg-rose-500" : row.percent >= 80 ? "bg-emerald-500" : "bg-blue-600"
                        }`}
                        style={{ width: `${Math.min(100, Math.max(0, row.percent))}%` }}
                      />
                    </div>
                  </div>
                ))
              )}
            </div>
          </section>
        </div>

        {report.essayItems && report.essayItems.length > 0 && (
          <section
            data-testid="result-essay-rubric-section"
            className="rounded-2xl border border-indigo-200 bg-white p-5 shadow-xs space-y-3"
          >
            <h3 className="text-base font-extrabold text-slate-900">
              ✍️ Chi tiết Chấm Tự luận (AI Rubric / Giáo viên)
            </h3>
            <div className="space-y-3">
              {report.essayItems.map((item, idx) => (
                <div
                  key={`${item.questionLabel}-${idx}`}
                  className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 text-xs space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-extrabold text-slate-900">{item.questionLabel}</span>
                    <div className="flex items-center gap-2">
                      {item.status === "REQUIRES_RUBRIC_GRADING" ? (
                        <span className="rounded-full bg-blue-100 px-2.5 py-0.5 font-bold text-blue-900">
                          Đang chờ AI chấm theo rubric...
                        </span>
                      ) : item.status === "REQUIRES_MANUAL_GRADING" ? (
                        <span className="rounded-full bg-amber-100 px-2.5 py-0.5 font-bold text-amber-900">
                          Chờ giáo viên chấm tay
                        </span>
                      ) : (
                        <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 font-bold text-emerald-900">
                          {item.gradedByAi ? "AI đã chấm (RUBRIC_AI)" : "Đã chấm"}{" "}
                          {item.earnedPoints !== null
                            ? `· ${item.earnedPoints}${item.maxPoints !== null ? `/${item.maxPoints}` : ""} điểm`
                            : ""}
                        </span>
                      )}
                    </div>
                  </div>
                  {item.rubricFeedback && (
                    <div className="rounded-lg bg-white p-3 text-slate-800 border border-slate-200">
                      <strong>Nhận xét chấm điểm:</strong>{" "}
                      <QuestionContent text={item.rubricFeedback} kind="explanation" />
                    </div>
                  )}
                  {item.referenceSolution && (
                    <div className="rounded-lg bg-indigo-50/60 p-3 text-indigo-950 border border-indigo-200">
                      <strong>Đáp án tham khảo:</strong>{" "}
                      <QuestionContent text={item.referenceSolution} kind="explanation" />
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
