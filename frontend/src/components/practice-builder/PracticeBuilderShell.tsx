"use client";

import { useRouter } from "next/navigation";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { SiteFooter } from "@/components/site/SiteFooter";
import { SiteHeader } from "@/components/site/SiteHeader";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import { EmptyState, ErrorBoundary, LoadingSkeleton } from "@/components/workspace/WorkspaceStateViews";
import {
  EXAM_KIND_LABEL,
  ITEM_TYPE_LABEL,
  ITEM_TYPES,
  LEVEL_LABEL,
  LEVELS,
  STRUCTURE_PRESETS,
  available,
  availableOfType,
  bookChapters,
  buildBlueprintRequest,
  builderBlocker,
  cellKey,
  clampCount,
  draftTotal,
  problemMessage,
  type BuilderState,
  type Counts,
  type ExamKind,
  type GenerateResponse,
  type Level,
  type MatrixDraft,
  type MatrixLesson,
  type MatrixTree,
  type PaperQuota,
  type PreviewResponse,
  type PublicCurriculumVersion,
  type StudentItemType,
} from "@/lib/practice-builder";
import { workspaceCall } from "@/lib/workspace-api";

const SUBJECT_LABEL: Record<string, string> = {
  MATH: "Toán",
  PHYSICS: "Vật lí",
  CHEMISTRY: "Hoá học",
  BIOLOGY: "Sinh học",
};

const INITIAL_STATE: BuilderState = {
  versionId: "",
  kind: "MIDTERM_PREP",
  lessonIds: [],
  cutoffId: null,
  source: "RANDOM_BY_TOPIC",
  random: {
    singleChoice: 12,
    trueFalse: 4,
    shortNumeric: 6,
    mix: { NB: 1, TH: 1, VD: 1, VDC: 1 },
    lessonIds: [],
    skillIds: [],
  },
  matrix: {},
  fillPolicy: "RELAXED",
  delivery: "PRACTICE",
  durationMinutes: 90,
  seed: null,
};

export interface PracticeBuilderShellProps {
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function PracticeBuilderShell({ fetchFn, apiBase = "" }: PracticeBuilderShellProps) {
  const router = useRouter();
  const [versions, setVersions] = useState<PublicCurriculumVersion[] | null>(null);
  const [state, setState] = useState<BuilderState>(INITIAL_STATE);
  const [tree, setTree] = useState<MatrixTree | null>(null);
  const [treeLoading, setTreeLoading] = useState(false);
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ message: string; status: number | null } | null>(null);
  const [quota, setQuota] = useState<PaperQuota | null>(null);
  const [bookTotals, setBookTotals] = useState<Record<string, number> | null>(null);

  // 0. how many papers the learner may still build today (the server enforces it on /generate)
  const loadQuota = useCallback(() => {
    void workspaceCall<PaperQuota>({
      url: "/api/v1/practice-blueprints/quota",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => setQuota(res.ok ? (res.data ?? null) : null));
  }, [fetchFn, apiBase]);
  useEffect(() => loadQuota(), [loadQuota]);

  const patch = useCallback((next: Partial<BuilderState>) => {
    setPreview(null);
    setState((prev) => ({ ...prev, ...next }));
  }, []);

  // 1. the published books (subject, grade, chapters, lessons) and how many questions each can draw
  useEffect(() => {
    let cancelled = false;
    const call = { method: "GET" as const, fetchFn, apiBase, redirectOn401: false };
    void Promise.all([
      workspaceCall<{ versions?: PublicCurriculumVersion[] }>({ url: "/api/v1/curriculum/public/tree", ...call }),
      workspaceCall<{ totals?: Record<string, number> }>({ url: "/api/v1/practice-blueprints/book-totals", ...call }),
    ]).then(([res, totalsRes]) => {
      if (cancelled) return;
      if (!res.ok) {
        setError({ message: problemMessage(res.problem, res.error), status: res.status });
        setVersions([]);
        return;
      }
      const list = res.data?.versions ?? [];
      // the counts only label the picker: without them every book is still offered
      const totals = totalsRes.ok ? (totalsRes.data?.totals ?? null) : null;
      setBookTotals(totals);
      setVersions(list);
      // open on the book with the most questions; without counts, the highest-grade Toán book
      const first = totals
        ? [...list].sort((a, b) => (totals[b.id] ?? 0) - (totals[a.id] ?? 0))[0]
        : ([...list]
            .filter((v) => v.subject_code === "MATH")
            .sort((a, b) => Number(b.grade_level) - Number(a.grade_level))[0] ?? list[0]);
      if (first) setState((prev) => (prev.versionId ? prev : { ...prev, versionId: first.id }));
    });
    return () => {
      cancelled = true;
    };
  }, [fetchFn, apiBase]);

  const version = useMemo(() => versions?.find((v) => v.id === state.versionId) ?? null, [versions, state.versionId]);
  const chapters = useMemo(() => (version ? bookChapters(version) : []), [version]);

  // 2. the trimmed matrix tree with available counts, whenever the scope changes
  const scopeKey = `${state.versionId}|${state.kind}|${state.kind === "LESSON_DRILL" ? state.lessonIds.join(",") : state.cutoffId ?? "*"}`;
  useEffect(() => {
    if (!state.versionId || (state.kind === "LESSON_DRILL" && state.lessonIds.length === 0)) {
      setTree(null);
      return;
    }
    let cancelled = false;
    const params = new URLSearchParams({ curriculum_version_id: state.versionId });
    if (state.kind === "LESSON_DRILL") state.lessonIds.forEach((id) => params.append("lesson_ids", id));
    else if (state.cutoffId) params.set("cutoff_node_id", state.cutoffId);
    setTreeLoading(true);
    void workspaceCall<MatrixTree>({
      url: `/api/v1/practice-blueprints/matrix-tree?${params.toString()}`,
      method: "GET",
      fetchFn,
      apiBase,
    }).then((res) => {
      if (cancelled) return;
      setTreeLoading(false);
      if (!res.ok) {
        setTree(null);
        setError({ message: problemMessage(res.problem, res.error), status: res.status });
        return;
      }
      const loaded = res.data ?? null;
      setTree(loaded);
      if (loaded) {
        // lessons picked for the random paper must stay inside the new scope
        const inScope = new Set(loaded.scope_lesson_ids);
        const skillsInScope = new Set(
          loaded.chapters.flatMap((c) => c.lessons.flatMap((l) => l.skills.map((s) => s.id ?? ""))),
        );
        setState((prev) => ({
          ...prev,
          random: {
            ...prev.random,
            lessonIds: prev.random.lessonIds.filter((id) => inScope.has(id)),
            skillIds: prev.random.skillIds.filter((id) => skillsInScope.has(id)),
          },
        }));
      }
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- scopeKey captures the scope fields
  }, [scopeKey, fetchFn, apiBase]);

  const blocker = builderBlocker(state, tree);

  const runPreview = async () => {
    setBusy(true);
    setError(null);
    const res = await workspaceCall<PreviewResponse>({
      url: "/api/v1/practice-blueprints/preview",
      json: buildBlueprintRequest(state),
      fetchFn,
      apiBase,
    });
    setBusy(false);
    if (!res.ok) {
      setPreview(null);
      setError({ message: shortageMessage(res.problem, res.error), status: res.status });
      return;
    }
    setPreview(res.data ?? null);
  };

  const runGenerate = async () => {
    setBusy(true);
    setError(null);
    // reuse the previewed seed: the learner gets exactly the paper the preview described
    const request = buildBlueprintRequest(preview ? { ...state, seed: preview.seed } : state);
    const res = await workspaceCall<GenerateResponse>({
      url: "/api/v1/practice-blueprints/generate",
      json: request,
      fetchFn,
      apiBase,
      timeoutMs: 60_000,
    });
    setBusy(false);
    loadQuota();
    if (!res.ok || !res.data) {
      setError({
        message: res.ok ? "Máy chủ không trả về đề." : shortageMessage(res.problem, res.error),
        status: res.ok ? null : res.status,
      });
      return;
    }
    if (res.data.delivery === "TIMED" && res.data.attempt_id) {
      router.push(`/phong-thi/${encodeURIComponent(res.data.attempt_id)}`);
    } else if (res.data.practice_session_id) {
      router.push(`/luyen-de/${encodeURIComponent(res.data.practice_session_id)}`);
    }
  };

  const totalQuestions =
    state.source === "RANDOM_BY_TOPIC"
      ? state.random.singleChoice + state.random.trueFalse + state.random.shortNumeric
      : draftTotal(state.matrix);

  return (
    <ErrorBoundary>
      <div className="min-h-screen bg-[var(--bg-canvas)]">
        <SiteHeader active="de-thi" />
        <main className="container-x py-6 sm:py-8" data-testid="practice-builder">
          <nav aria-label="Breadcrumb" className="muted flex items-center gap-1.5 text-xs">
            <Link href="/" className="hover:text-blue-600 hover:underline">
              Trang chủ
            </Link>
            <span aria-hidden>›</span>
            <span className="font-semibold text-slate-800 dark:text-slate-100">Tự tạo đề luyện tập</span>
          </nav>

          <div className="mt-4 flex flex-col justify-between gap-3 md:flex-row md:items-end">
            <div className="max-w-2xl">
              <p className="text-xs font-extrabold uppercase tracking-[0.14em] text-blue-600 dark:text-blue-400">
                Luyện đề theo ý bạn
              </p>
              <h1 className="h-page mt-1">Tự tạo đề luyện tập</h1>
              <p className="muted mt-1 text-sm">
                Chọn môn, phạm vi kiến thức, dạng bài và cấu trúc đề. Hệ thống bốc câu từ ngân hàng đã kiểm duyệt và chấm
                ngay.
              </p>
            </div>
            {quota && (
              <p
                data-testid="builder-quota"
                className={`chip self-start md:self-auto ${
                  quota.remaining > 0
                    ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300"
                    : "bg-rose-50 text-rose-700 dark:bg-rose-500/10 dark:text-rose-300"
                }`}
              >
                {quota.remaining > 0
                  ? `Hôm nay còn ${quota.remaining}/${quota.limit} lượt tạo đề`
                  : `Đã dùng hết ${quota.limit} lượt tạo đề hôm nay — quay lại sau 0 giờ`}
              </p>
            )}
          </div>

          {error && (
            <div className="mt-4">
              <WorkspaceApiAlert message={error.message} status={error.status} onDismiss={() => setError(null)} />
            </div>
          )}

          {versions === null ? (
            <div className="mt-6">
              <LoadingSkeleton title="Đang tải chương trình học..." />
            </div>
          ) : versions.length === 0 ? (
            <div className="mt-6">
              <EmptyState
                title="Chưa có chương trình học"
                description="Chưa có bộ sách nào được xuất bản để tạo đề."
                actionLabel="Tải lại"
                onAction={() => window.location.reload()}
              />
            </div>
          ) : (
            <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
              <div className="min-w-0 space-y-5">
                <Section step={1} title="Môn học, lớp và loại đề">
                  <label className="label" htmlFor="builder-version">
                    Môn / lớp
                  </label>
                  <select
                    id="builder-version"
                    data-testid="builder-version"
                    className="input max-w-xl"
                    value={state.versionId}
                    onChange={(e) => patch({ versionId: e.target.value, lessonIds: [], cutoffId: null, matrix: {} })}
                  >
                    {bookTotals ? (
                      // books that can make a paper first, with their size; the rest marked as being filled
                      <>
                        <optgroup label="Đã có câu hỏi">
                          {versions
                            .filter((v) => (bookTotals[v.id] ?? 0) > 0)
                            .map((v) => (
                              <option key={v.id} value={v.id}>
                                {bookLabel(v)} · {bookTotals[v.id]} câu
                              </option>
                            ))}
                        </optgroup>
                        <optgroup label="Đang cập nhật">
                          {versions
                            .filter((v) => !(bookTotals[v.id] ?? 0))
                            .map((v) => (
                              <option key={v.id} value={v.id} data-testid={`builder-version-empty-${v.id}`}>
                                {bookLabel(v)} (đang cập nhật)
                              </option>
                            ))}
                        </optgroup>
                      </>
                    ) : (
                      versions.map((v) => (
                        <option key={v.id} value={v.id}>
                          {bookLabel(v)}
                        </option>
                      ))
                    )}
                  </select>
                  <p className="label mt-4">Loại đề</p>
                  <div className="tabbar" role="tablist" aria-label="Loại đề">
                    {(Object.keys(EXAM_KIND_LABEL) as ExamKind[]).map((kind) => (
                      <button
                        key={kind}
                        type="button"
                        role="tab"
                        aria-selected={state.kind === kind}
                        data-testid={`builder-kind-${kind}`}
                        onClick={() => patch({ kind, lessonIds: [], cutoffId: null, matrix: {} })}
                        className="tab"
                      >
                        {EXAM_KIND_LABEL[kind]}
                      </button>
                    ))}
                  </div>
                </Section>

                <Section
                  step={2}
                  title={state.kind === "LESSON_DRILL" ? "Chọn bài cần luyện" : "Giới hạn kiến thức đến chương / bài"}
                >
                  {state.kind === "LESSON_DRILL" ? (
                    <div className="grid gap-3 md:grid-cols-2">
                      {chapters.map((ch) => (
                        <fieldset key={ch.id} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
                          <legend className="px-1 text-xs font-extrabold text-slate-700 dark:text-slate-200">{ch.title}</legend>
                          {ch.lessons.map((lesson) => (
                            <label key={lesson.id} className="flex items-center gap-2 py-1 text-sm">
                              <input
                                type="checkbox"
                                className="h-4 w-4 accent-blue-600"
                                checked={state.lessonIds.includes(lesson.id)}
                                onChange={(e) =>
                                  patch({
                                    lessonIds: e.target.checked
                                      ? [...state.lessonIds, lesson.id]
                                      : state.lessonIds.filter((id) => id !== lesson.id),
                                    matrix: {},
                                  })
                                }
                              />
                              {lesson.title}
                            </label>
                          ))}
                        </fieldset>
                      ))}
                    </div>
                  ) : (
                    <>
                      <label className="label" htmlFor="builder-cutoff">
                        Học đến
                      </label>
                      <select
                        id="builder-cutoff"
                        data-testid="builder-cutoff"
                        className="input max-w-xl"
                        value={state.cutoffId ?? ""}
                        onChange={(e) => patch({ cutoffId: e.target.value || null, matrix: {} })}
                      >
                        <option value="">Toàn bộ chương trình</option>
                        {chapters.map((ch) => (
                          <optgroup key={ch.id} label={ch.title}>
                            <option value={ch.id}>Hết {ch.title}</option>
                            {ch.lessons.map((lesson) => (
                              <option key={lesson.id} value={lesson.id}>
                                Đến {lesson.title}
                              </option>
                            ))}
                          </optgroup>
                        ))}
                      </select>
                    </>
                  )}
                  {treeLoading && <p className="muted mt-3 text-xs">Đang đếm câu hỏi khả dụng…</p>}
                  {tree && (
                    <div className="mt-3 flex flex-wrap gap-2 text-xs" data-testid="builder-pool-total">
                      <span className="chip bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300">
                        Ngân hàng có {tree.counts.total} câu khả dụng
                      </span>
                      {ITEM_TYPES.map((t) => (
                        <span key={t} className="chip bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                          {ITEM_TYPE_LABEL[t]} {availableOfType(tree.counts, t)}
                        </span>
                      ))}
                    </div>
                  )}
                </Section>

                {tree && (
                  <Section step={3} title="Cấu trúc đề">
                    <div className="tabbar mb-4" role="tablist" aria-label="Cách chọn cấu trúc">
                      <button
                        type="button"
                        role="tab"
                        aria-selected={state.source === "RANDOM_BY_TOPIC"}
                        className="tab"
                        onClick={() => patch({ source: "RANDOM_BY_TOPIC", fillPolicy: "RELAXED" })}
                      >
                        Ngẫu nhiên theo bài / dạng
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={state.source === "CUSTOM_MATRIX"}
                        data-testid="builder-source-matrix"
                        className="tab"
                        onClick={() => patch({ source: "CUSTOM_MATRIX", fillPolicy: "STRICT" })}
                      >
                        Tự chọn theo ma trận
                      </button>
                    </div>
                    {state.source === "RANDOM_BY_TOPIC" ? (
                      <RandomPanel state={state} tree={tree} patch={patch} />
                    ) : (
                      <MatrixPanel tree={tree} draft={state.matrix} onChange={(matrix) => patch({ matrix })} />
                    )}
                    <label className="mt-4 flex items-center gap-2 text-sm">
                      <input
                        type="checkbox"
                        className="h-4 w-4 accent-blue-600"
                        checked={state.fillPolicy === "RELAXED"}
                        onChange={(e) => patch({ fillPolicy: e.target.checked ? "RELAXED" : "STRICT" })}
                      />
                      Thiếu câu thì cho phép lấy câu ở mức độ / dạng / bài lân cận
                    </label>
                  </Section>
                )}

                {tree && (
                  <Section step={4} title="Cách làm bài">
                    <div className="grid gap-3 sm:grid-cols-2">
                      <button
                        type="button"
                        onClick={() => patch({ delivery: "PRACTICE" })}
                        className={`opt flex-col ${state.delivery === "PRACTICE" ? "opt-selected" : ""}`}
                      >
                        <span className="font-extrabold">Tự luyện</span>
                        <span className="muted text-xs">Chấm ngay từng câu, có gợi ý và lời giải.</span>
                      </button>
                      <button
                        type="button"
                        data-testid="builder-delivery-timed"
                        onClick={() => patch({ delivery: "TIMED" })}
                        className={`opt flex-col ${state.delivery === "TIMED" ? "opt-selected" : ""}`}
                      >
                        <span className="font-extrabold">Thi thử bấm giờ</span>
                        <span className="muted text-xs">Như phòng thi thật, nộp bài rồi mới xem điểm.</span>
                      </button>
                    </div>
                    {state.delivery === "TIMED" && (
                      <label className="mt-4 flex items-center gap-3 text-sm font-semibold">
                        Thời gian (phút)
                        <input
                          type="number"
                          min={5}
                          max={240}
                          value={state.durationMinutes ?? ""}
                          onChange={(e) => patch({ durationMinutes: e.target.value ? Number(e.target.value) : null })}
                          className="input w-24 py-1.5"
                        />
                      </label>
                    )}
                  </Section>
                )}
              </div>

              <aside className="space-y-4 lg:sticky lg:top-32 lg:self-start" aria-label="Tóm tắt đề">
                <div className="card p-5">
                  <p className="text-[11px] font-extrabold uppercase tracking-wide text-slate-500">Tóm tắt đề</p>
                  <dl className="mt-3 space-y-2 text-sm">
                    <div className="flex justify-between gap-3">
                      <dt className="muted">Môn / lớp</dt>
                      <dd className="text-right font-bold">
                        {version ? `${SUBJECT_LABEL[version.subject_code] ?? version.subject_code} ${version.grade_level}` : "—"}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-3">
                      <dt className="muted">Loại đề</dt>
                      <dd className="text-right font-bold">{EXAM_KIND_LABEL[state.kind]}</dd>
                    </div>
                    <div className="flex justify-between gap-3">
                      <dt className="muted">Cách làm</dt>
                      <dd className="text-right font-bold">
                        {state.delivery === "TIMED" ? `Bấm giờ ${state.durationMinutes ?? "?"} phút` : "Tự luyện"}
                      </dd>
                    </div>
                  </dl>
                  <div className="mt-4 rounded-2xl bg-blue-50 p-4 text-center dark:bg-blue-500/10">
                    <p className="text-3xl font-extrabold text-blue-700 dark:text-blue-300">{tree ? totalQuestions : "—"}</p>
                    <p className="muted text-xs font-semibold">câu hỏi</p>
                  </div>
                  {tree && blocker && (
                    <p
                      className="mt-3 rounded-xl bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-800 dark:bg-amber-400/10 dark:text-amber-300"
                      data-testid="builder-blocker"
                    >
                      {blocker}
                    </p>
                  )}
                  {!tree && (
                    <p className="muted mt-3 text-xs">
                      {state.kind === "LESSON_DRILL" ? "Chọn ít nhất một bài để bắt đầu." : "Đang chuẩn bị phạm vi kiến thức…"}
                    </p>
                  )}
                  <div className="mt-4 flex flex-col gap-2">
                    <button
                      type="button"
                      data-testid="builder-generate"
                      disabled={!tree || !!blocker || busy || quota?.remaining === 0}
                      onClick={() => void runGenerate()}
                      className="btn btn-primary disabled:opacity-50"
                    >
                      {busy ? "Đang tạo đề…" : state.delivery === "TIMED" ? "Tạo đề & vào phòng thi" : "Tạo đề & luyện ngay"}
                    </button>
                    <button
                      type="button"
                      disabled={!tree || !!blocker || busy}
                      onClick={() => void runPreview()}
                      className="btn btn-ghost disabled:opacity-50"
                    >
                      Kiểm tra ngân hàng
                    </button>
                  </div>
                </div>

                {preview && (
                  <div
                    className="card border-emerald-200 p-4 text-sm dark:border-emerald-500/30"
                    data-testid="builder-preview"
                  >
                    <p className="font-extrabold text-emerald-700 dark:text-emerald-300">
                      Bốc được {preview.selected_questions}/{preview.requested_questions} câu
                    </p>
                    <p className="muted mt-1 text-xs">
                      {Object.entries(preview.by_section)
                        .map(([k, n]) => `${k.replace("PART_", "P.").replace(/_.*$/, "")}: ${n}`)
                        .join(" · ")}
                    </p>
                    {preview.warnings.map((w) => (
                      <p key={w} className="mt-2 text-xs text-amber-800 dark:text-amber-300">
                        ⚠ {w}
                      </p>
                    ))}
                  </div>
                )}
              </aside>
            </div>
          )}
        </main>
        <SiteFooter />
      </div>
    </ErrorBoundary>
  );
}

interface ShortfallLike {
  item_type: string;
  difficulty_level: string;
  required: number;
  selected: number;
}

function shortageMessage(problem: { detail?: string; title?: string } | undefined, fallback: string) {
  const shortfalls = (problem as { shortfalls?: ShortfallLike[] } | undefined)?.shortfalls;
  if (Array.isArray(shortfalls) && shortfalls.length > 0) {
    const lines = shortfalls
      .slice(0, 4)
      .map((s) => `${ITEM_TYPE_LABEL[s.item_type as StudentItemType] ?? s.item_type} ${s.difficulty_level}: có ${s.selected}/${s.required}`);
    return `Ngân hàng không đủ câu cho ${shortfalls.length} ô — ${lines.join("; ")}. Hãy giảm số câu hoặc cho phép lấy câu lân cận.`;
  }
  return problemMessage(problem, fallback);
}

function bookLabel(v: PublicCurriculumVersion): string {
  return v.title || `${SUBJECT_LABEL[v.subject_code] ?? v.subject_code} ${v.grade_level}`;
}

function Section({ step, title, children }: { step: number; title: string; children: React.ReactNode }) {
  return (
    <section className="card p-5 sm:p-6">
      <h2 className="mb-4 flex items-center gap-2.5 text-base font-extrabold">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-blue-600 text-xs font-extrabold text-white">
          {step}
        </span>
        {title}
      </h2>
      {children}
    </section>
  );
}

function RandomPanel({
  state,
  tree,
  patch,
}: {
  state: BuilderState;
  tree: MatrixTree;
  patch: (next: Partial<BuilderState>) => void;
}) {
  const r = state.random;
  const setRandom = (next: Partial<BuilderState["random"]>) => patch({ random: { ...r, ...next } });
  const lessons = tree.chapters.flatMap((c) => c.lessons);
  // the "dạng" of the lessons the paper covers (all lessons when none is picked)
  const skillLessons = lessons.filter(
    (l) => (r.lessonIds.length === 0 || r.lessonIds.includes(l.id)) && l.skills.some((s) => s.id && s.counts.total > 0),
  );
  const counts: [StudentItemType, keyof BuilderState["random"]][] = [
    ["SINGLE_CHOICE", "singleChoice"],
    ["CLUSTER_TRUE_FALSE", "trueFalse"],
    ["SHORT_NUMERIC", "shortNumeric"],
  ];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        {STRUCTURE_PRESETS.map((p) => (
          <button
            key={p.key}
            type="button"
            className="btn btn-soft btn-sm"
            onClick={() =>
              patch({
                random: { ...r, singleChoice: p.singleChoice, trueFalse: p.trueFalse, shortNumeric: p.shortNumeric },
                durationMinutes: p.minutes,
              })
            }
          >
            {p.label}
          </button>
        ))}
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        {counts.map(([type, field]) => (
          <label key={type} className="text-sm font-semibold">
            {ITEM_TYPE_LABEL[type]}
            <input
              type="number"
              min={0}
              max={100}
              value={r[field] as number}
              onChange={(e) => setRandom({ [field]: Math.max(0, Number(e.target.value) || 0) })}
              className="input mt-1 py-1.5"
            />
            <span className="muted text-xs font-normal">Có sẵn: {availableOfType(tree.counts, type)}</span>
          </label>
        ))}
      </div>
      <div>
        <p className="label">Tỉ lệ mức độ (trọng số)</p>
        <div className="mt-1 grid gap-3 sm:grid-cols-4">
          {LEVELS.map((lv) => (
            <label key={lv} className="muted text-xs font-semibold">
              {LEVEL_LABEL[lv]} ({lv})
              <input
                type="number"
                min={0}
                max={100}
                value={r.mix[lv]}
                onChange={(e) => setRandom({ mix: { ...r.mix, [lv]: Math.max(0, Number(e.target.value) || 0) } })}
                className="input mt-1 py-1.5"
              />
            </label>
          ))}
        </div>
      </div>
      {lessons.length > 1 && (
        <details className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
          <summary className="cursor-pointer text-sm font-bold">
            Chỉ bao phủ một số bài ({r.lessonIds.length === 0 ? "tất cả" : `${r.lessonIds.length} bài`})
          </summary>
          <div className="mt-2 grid gap-1 md:grid-cols-2">
            {lessons.map((lesson) => (
              <label key={lesson.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={r.lessonIds.includes(lesson.id)}
                  onChange={(e) =>
                    setRandom({
                      lessonIds: e.target.checked
                        ? [...r.lessonIds, lesson.id]
                        : r.lessonIds.filter((id) => id !== lesson.id),
                    })
                  }
                />
                {lesson.title} <span className="text-xs text-slate-400">({lesson.counts.total})</span>
              </label>
            ))}
          </div>
        </details>
      )}
      {skillLessons.length > 0 && (
        <details className="rounded-xl border border-emerald-200 p-3 dark:border-emerald-500/30" data-testid="random-skill-filter">
          <summary className="cursor-pointer text-sm font-bold">
            Chỉ bốc trong một số dạng ({r.skillIds.length === 0 ? "mọi dạng" : `${r.skillIds.length} dạng`})
          </summary>
          <div className="mt-2 space-y-3">
            {skillLessons.map((lesson) => (
              <div key={lesson.id}>
                <p className="text-xs font-bold text-slate-500">{lesson.title}</p>
                <div className="mt-1 grid gap-1 md:grid-cols-2">
                  {lesson.skills
                    .filter((s): s is typeof s & { id: string } => !!s.id && s.counts.total > 0)
                    .map((skill) => (
                      <label key={skill.id} className="flex items-start gap-2 text-sm">
                        <input
                          type="checkbox"
                          className="mt-1"
                          checked={r.skillIds.includes(skill.id)}
                          onChange={(e) =>
                            setRandom({
                              skillIds: e.target.checked
                                ? [...r.skillIds, skill.id]
                                : r.skillIds.filter((id) => id !== skill.id),
                            })
                          }
                        />
                        <span>
                          {skill.title ?? skill.code} <span className="text-xs text-slate-400">({skill.counts.total})</span>
                        </span>
                      </label>
                    ))}
                </div>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  );
}

function MatrixPanel({
  tree,
  draft,
  onChange,
}: {
  tree: MatrixTree;
  draft: MatrixDraft;
  onChange: (draft: MatrixDraft) => void;
}) {
  const setCell = (key: string, value: number) => {
    const next = { ...draft };
    if (value > 0) next[key] = value;
    else delete next[key];
    onChange(next);
  };
  return (
    <div className="space-y-2" data-testid="builder-matrix">
      <p className="text-xs text-slate-500">
        Nhập số câu cho từng ô (Dạng câu × Mức độ). Số nhỏ bên cạnh là số câu có sẵn trong ngân hàng.
      </p>
      {tree.chapters.map((chapter) => (
        <details key={chapter.id ?? chapter.code} open className="overflow-hidden rounded-xl border border-slate-200 dark:border-slate-700">
          <summary className="cursor-pointer bg-slate-50 px-3 py-2 text-sm font-bold dark:bg-slate-800/60">
            {chapter.title} <span className="font-normal text-slate-500">· {chapter.counts.total} câu</span>
          </summary>
          <div className="space-y-3 p-3">
            {chapter.lessons.map((lesson) => (
              <LessonMatrix key={lesson.id} lesson={lesson} draft={draft} setCell={setCell} />
            ))}
          </div>
        </details>
      ))}
    </div>
  );
}

function LessonMatrix({
  lesson,
  draft,
  setCell,
}: {
  lesson: MatrixLesson;
  draft: MatrixDraft;
  setCell: (key: string, value: number) => void;
}) {
  const namedSkills = lesson.skills.filter((s) => s.id);
  return (
    <div className="rounded-xl border border-slate-100 dark:border-slate-800">
      <p className="px-2 pt-2 text-sm font-bold">
        {lesson.title} <span className="text-xs font-normal text-slate-500">({lesson.counts.total} câu)</span>
      </p>
      <CountGrid
        idPrefix={lesson.id}
        counts={lesson.counts}
        valueOf={(t, lv) => draft[cellKey(lesson.id, null, t, lv)] ?? 0}
        onSet={(t, lv, n) => setCell(cellKey(lesson.id, null, t, lv), n)}
      />
      {namedSkills.length > 0 && (
        <details className="px-2 pb-2">
          <summary className="cursor-pointer text-xs font-semibold text-blue-700">
            Chọn chi tiết theo dạng ({namedSkills.length})
          </summary>
          {namedSkills.map((skill) => (
            <div key={skill.id} className="mt-2">
              <p className="text-xs font-semibold">{skill.title ?? skill.code}</p>
              <CountGrid
                idPrefix={`${lesson.id}-${skill.id}`}
                counts={skill.counts}
                valueOf={(t, lv) => draft[cellKey(lesson.id, skill.id, t, lv)] ?? 0}
                onSet={(t, lv, n) => setCell(cellKey(lesson.id, skill.id, t, lv), n)}
              />
            </div>
          ))}
        </details>
      )}
    </div>
  );
}

function CountGrid({
  idPrefix,
  counts,
  valueOf,
  onSet,
}: {
  idPrefix: string;
  counts: Counts;
  valueOf: (t: StudentItemType, lv: Level) => number;
  onSet: (t: StudentItemType, lv: Level, n: number) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-xs">
        <thead>
          <tr className="text-slate-500">
            <th className="px-2 py-1 text-left font-semibold">Dạng câu</th>
            {LEVELS.map((lv) => (
              <th key={lv} className="px-2 py-1 font-semibold" title={LEVEL_LABEL[lv]}>
                {lv}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {ITEM_TYPES.map((t) => (
            <tr key={t}>
              <td className="px-2 py-1">{ITEM_TYPE_LABEL[t]}</td>
              {LEVELS.map((lv) => {
                const have = available(counts, t, lv);
                const value = valueOf(t, lv);
                return (
                  <td key={lv} className="px-2 py-1 text-center">
                    <input
                      aria-label={`${ITEM_TYPE_LABEL[t]} ${lv}`}
                      data-testid={`cell-${idPrefix}-${t}-${lv}`}
                      type="number"
                      min={0}
                      max={have}
                      disabled={have === 0}
                      value={value || ""}
                      placeholder="0"
                      onChange={(e) => onSet(t, lv, clampCount(e.target.value, have))}
                      className="w-14 rounded-lg border border-slate-200 bg-white px-1 py-1 text-center focus:border-blue-500 focus:outline-none disabled:bg-slate-100 dark:border-slate-700 dark:bg-slate-950 dark:disabled:bg-slate-800"
                    />
                    <span className={`ml-1 ${have === 0 ? "text-slate-300" : "text-slate-400"}`}>/{have}</span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
