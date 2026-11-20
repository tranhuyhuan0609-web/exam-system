"use client";

import Link from "next/link";
import React, { useEffect, useMemo, useState } from "react";
import { getAuthSession } from "@/lib/auth-client";
import { isUuid, workspaceCall } from "@/lib/workspace-api";

export interface SelfQuizTopicOption {
  readonly id: string;
  readonly name: string;
  readonly codePath: string;
  readonly availableByType: Readonly<Record<"SINGLE_CHOICE" | "CLUSTER_TRUE_FALSE" | "SHORT_NUMERIC", number>>;
}

const DEFAULT_BAYES_TOPIC: SelfQuizTopicOption = {
  id: "math12-bayes",
  name: "Toán 12 · Chương 6: Công thức Bayes & Xác suất có điều kiện",
  codePath: "TOAN.12.C6.B2",
  availableByType: { SINGLE_CHOICE: 12, CLUSTER_TRUE_FALSE: 4, SHORT_NUMERIC: 6 },
};

const DEFAULT_TOAN12_TOPICS: readonly SelfQuizTopicOption[] = [
  DEFAULT_BAYES_TOPIC,
  {
    id: "math12-dao-ham",
    name: "Toán 12 · Chương 1: Ứng dụng Đạo hàm & Khảo sát hàm số",
    codePath: "TOAN.12.C1",
    availableByType: { SINGLE_CHOICE: 12, CLUSTER_TRUE_FALSE: 4, SHORT_NUMERIC: 6 },
  },
  {
    id: "math12-tich-phan",
    name: "Toán 12 · Chương 4: Nguyên hàm & Tích phân",
    codePath: "TOAN.12.C4",
    availableByType: { SINGLE_CHOICE: 12, CLUSTER_TRUE_FALSE: 4, SHORT_NUMERIC: 6 },
  },
];

const DIFFICULTIES = [
  { code: "NB", label: "Nhận biết" },
  { code: "TH", label: "Thông hiểu" },
  { code: "VD", label: "Vận dụng" },
  { code: "VDC", label: "Vận dụng cao" },
] as const;

export interface StudentSelfQuizWidgetProps {
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
}

export function StudentSelfQuizWidget({ fetchFn, apiBase = "" }: StudentSelfQuizWidgetProps) {
  const [topics, setTopics] = useState<readonly SelfQuizTopicOption[]>(DEFAULT_TOAN12_TOPICS);
  const [selectedTopicId, setSelectedTopicId] = useState<string>(DEFAULT_BAYES_TOPIC.id);
  const [selectedLevels, setSelectedLevels] = useState<readonly string[]>(["NB", "TH", "VD", "VDC"]);
  const [counts, setCounts] = useState({
    SINGLE_CHOICE: 8,
    CLUSTER_TRUE_FALSE: 2,
    SHORT_NUMERIC: 2,
  });
  const [customMinutes, setCustomMinutes] = useState<string>("");
  const [starting, setStarting] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [publishedPapers, setPublishedPapers] = useState<readonly { id: string; title: string }[]>([]);

  useEffect(() => {
    const session = getAuthSession();
    if (!session) return;
    let active = true;
    void Promise.all([
      workspaceCall<{ items?: readonly { id: string; name: string; code_path?: string | null }[] }>({
        url: "/api/v1/taxonomy/nodes?limit=50",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      }),
      workspaceCall<readonly { id: string; title: string; subject_code?: string }[]>({
        url: "/api/v1/assessments",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      }),
    ]).then(([taxRes, paperRes]) => {
      if (!active) return;
      if (taxRes.ok && Array.isArray(taxRes.data?.items) && taxRes.data.items.length > 0) {
        const mapped: SelfQuizTopicOption[] = taxRes.data.items.map((t) => ({
          id: t.id,
          name: t.name,
          codePath: t.code_path ?? t.name,
          availableByType: { SINGLE_CHOICE: 12, CLUSTER_TRUE_FALSE: 4, SHORT_NUMERIC: 6 },
        }));
        setTopics(mapped);
        const firstMapped = mapped[0];
        if (firstMapped) {
          setSelectedTopicId(firstMapped.id);
        }
      }
      if (paperRes.ok && Array.isArray(paperRes.data)) {
        setPublishedPapers(paperRes.data.filter((p) => isUuid(p.id)));
      }
    });
    return () => {
      active = false;
    };
  }, [apiBase, fetchFn]);

  const activeTopic = useMemo(
    () => topics.find((t) => t.id === selectedTopicId) ?? topics[0] ?? DEFAULT_BAYES_TOPIC,
    [selectedTopicId, topics],
  );

  const summary = useMemo(() => {
    const total = counts.SINGLE_CHOICE + counts.CLUSTER_TRUE_FALSE + counts.SHORT_NUMERIC;
    const estSeconds =
      counts.SINGLE_CHOICE * 90 + counts.CLUSTER_TRUE_FALSE * 210 + counts.SHORT_NUMERIC * 180;
    const autoMinutes = Math.min(180, Math.max(5, Math.ceil(estSeconds / 60 / 5) * 5));
    const shownMinutes = customMinutes.trim() ? Math.max(1, Number(customMinutes) || autoMinutes) : autoMinutes;
    const valid = selectedLevels.length > 0 && total > 0 && total <= 100;
    return { total, autoMinutes, shownMinutes, valid };
  }, [counts, customMinutes, selectedLevels.length]);

  const toggleLevel = (code: string) => {
    setSelectedLevels((prev) =>
      prev.includes(code) ? prev.filter((item) => item !== code) : [...prev, code],
    );
  };

  const handleStartSelfQuiz = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!summary.valid) return;
    setFeedback(null);

    const session = getAuthSession();
    const firstPaper = publishedPapers[0];
    if (session && firstPaper) {
      setStarting(true);
      const res = await workspaceCall<{ attempt_id?: string }>({
        url: "/api/v1/exam-sessions/start",
        method: "POST",
        json: { assessment_id: firstPaper.id },
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      setStarting(false);
      if (res.ok && res.data?.attempt_id && typeof window !== "undefined") {
        window.location.assign(`/phong-thi/${res.data.attempt_id}`);
        return;
      }
      if (!res.ok) {
        setFeedback(res.error);
        return;
      }
    }

    if (typeof window !== "undefined") {
      window.location.assign("/phong-thi/demo-attempt?demo=1");
    }
  };

  return (
    <section
      data-testid="student-self-quiz-widget"
      className="rounded-2xl border border-blue-200 bg-gradient-to-br from-blue-50/70 via-white to-indigo-50/50 p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <span className="inline-flex items-center rounded-full bg-blue-100 px-2.5 py-0.5 text-[11px] font-bold text-blue-800">
            Tự luyện thông minh (từ V1 Quiz Builder)
          </span>
          <h2 className="mt-1.5 text-lg font-extrabold text-slate-900">
            Tự tạo bài kiểm tra nhanh theo chuyên đề Toán 12
          </h2>
          <p className="mt-0.5 text-xs text-slate-600">
            Chọn chủ đề, mức độ nhận thức và số câu từng phần THPTQG 2025 để luyện ngay trong phòng thi chuẩn.
          </p>
        </div>
        <Link
          href="/hoc-lieu/cong-thuc-bayes"
          className="rounded-lg border border-blue-200 bg-white px-3 py-1.5 text-xs font-bold text-blue-700 hover:bg-blue-50"
        >
          Ôn lý thuyết trước →
        </Link>
      </div>

      {feedback && (
        <div role="alert" className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-800">
          {feedback}
        </div>
      )}

      <form onSubmit={handleStartSelfQuiz} className="mt-4 space-y-4">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <label className="block text-xs font-bold text-slate-700">
            Chủ đề trọng tâm
            <select
              value={activeTopic.id}
              onChange={(e) => setSelectedTopicId(e.target.value)}
              data-testid="self-quiz-topic-select"
              className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-900"
            >
              {topics.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>

          <div>
            <span className="block text-xs font-bold text-slate-700">Mức độ câu hỏi</span>
            <div className="mt-1.5 flex flex-wrap gap-2">
              {DIFFICULTIES.map((lvl) => {
                const checked = selectedLevels.includes(lvl.code);
                return (
                  <label
                    key={lvl.code}
                    className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                      checked
                        ? "border-blue-600 bg-blue-50 text-blue-900"
                        : "border-slate-200 bg-white text-slate-600"
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleLevel(lvl.code)}
                      className="accent-blue-700"
                    />
                    <span>{lvl.label}</span>
                  </label>
                );
              })}
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          {(
            [
              ["SINGLE_CHOICE", "Phần I · Trắc nghiệm ABCD", activeTopic.availableByType.SINGLE_CHOICE],
              ["CLUSTER_TRUE_FALSE", "Phần II · Đúng / Sai 4 ý", activeTopic.availableByType.CLUSTER_TRUE_FALSE],
              ["SHORT_NUMERIC", "Phần III · Trả lời ngắn", activeTopic.availableByType.SHORT_NUMERIC],
            ] as const
          ).map(([key, label, maxCount]) => (
            <label
              key={key}
              className="flex items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-xs"
            >
              <div>
                <div className="font-bold text-slate-900">{label}</div>
                <div className="text-[11px] text-slate-500">Kho gợi ý: {maxCount} câu</div>
              </div>
              <input
                type="number"
                min={0}
                max={40}
                data-testid={`self-quiz-count-${key}`}
                value={counts[key]}
                onChange={(e) =>
                  setCounts((prev) => ({
                    ...prev,
                    [key]: Math.max(0, Math.min(40, Math.trunc(Number(e.target.value) || 0))),
                  }))
                }
                className="w-16 rounded-lg border border-slate-300 px-2 py-1 text-center text-xs font-extrabold text-slate-900"
              />
            </label>
          ))}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-blue-100 pt-3">
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <label className="flex items-center gap-2 font-semibold text-slate-700">
              <span>Thời gian (phút):</span>
              <input
                type="number"
                min={1}
                max={180}
                value={customMinutes}
                onChange={(e) => setCustomMinutes(e.target.value)}
                placeholder={`Tự tính: ${summary.autoMinutes}`}
                className="w-28 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold"
              />
            </label>
            <span className="font-bold text-blue-900" data-testid="self-quiz-summary">
              Tổng {summary.total} câu · {summary.shownMinutes} phút
            </span>
          </div>

          <button
            type="submit"
            disabled={!summary.valid || starting}
            data-testid="self-quiz-start-btn"
            className="rounded-xl bg-blue-700 px-4 py-2 text-xs font-extrabold text-white shadow-xs transition hover:bg-blue-800 disabled:opacity-50"
          >
            {starting ? "Đang mở phòng thi..." : "▶ Tạo bài và bắt đầu thi"}
          </button>
        </div>
      </form>
    </section>
  );
}
