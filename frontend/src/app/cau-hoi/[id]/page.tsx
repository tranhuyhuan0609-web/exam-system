import type { Metadata } from "next";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import React, { cache } from "react";
import { PublicSiteHeader } from "@/components/public/PublicSiteHeader";
import { SiteFooter } from "@/components/site/SiteFooter";
import { DragDropQuestionWidget } from "@/components/workspace/DragDropQuestionWidget";
import { resolveDragDropSpec } from "@/components/workspace/drag-drop-spec";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { questionHref, questionIdFromParam } from "@/lib/public-seo-links";
import {
  breadcrumbJsonLd,
  curriculumNodeTitle,
  fetchCurriculumVersions,
  fetchFreeLessons,
  fetchPublishedQuestions,
  formatCorrectAnswer,
  jsonLdScript,
  lessonForNodes,
  lessonHref,
  type PublicCorrectAnswer,
  type PublishedQuestionEntry,
  PublicBackendUnavailableError,
  readPublicJson,
  resolveSiteUrl,
  subjectHref,
  toPlainSnippet,
} from "@/lib/public-seo";

export interface PublicQuestionPageProps {
  params: Promise<{ id: string }>;
}

interface QuestionOption {
  readonly key?: string;
  readonly text?: string;
}

interface PublicQuestionRecord {
  readonly id: string;
  readonly stable_code: string;
  readonly item_type: string;
  readonly difficulty_level: string;
  readonly exam_framework_tags: readonly string[];
  readonly publication_status?: string;
  readonly visibility_scope?: string;
  readonly created_at?: string;
  readonly primary_taxonomy_node_id?: string | null;
  readonly curriculum_node_id?: string | null;
}

interface PublicQuestionStimulus {
  readonly id?: string;
  readonly stimulus_type?: string;
  readonly body?:
    | string
    | {
        readonly text?: string;
        readonly content?: string;
        readonly markdown?: string;
        readonly media?: unknown;
      }
    | null;
}

interface PublicQuestionDetailPayload {
  readonly question: PublicQuestionRecord;
  readonly shown_version: {
    readonly id: string;
    readonly version_no: number;
    readonly stem?: { readonly text?: string; readonly media?: unknown; readonly drag_drop?: unknown };
    readonly options?: readonly QuestionOption[];
    readonly created_at?: string;
  } | null;
  readonly stimulus?: PublicQuestionStimulus | null;
  /** FREE system questions only, and only while no school has the question in an assignment open now */
  readonly correct_answer?: PublicCorrectAnswer | null;
  readonly solution_summary?: string | null;
}

function extractStimulusContent(stimulus: PublicQuestionStimulus | null | undefined): {
  readonly text: string;
  readonly media: unknown;
} {
  if (!stimulus?.body) return { text: "", media: undefined };
  if (typeof stimulus.body === "string") {
    return { text: stimulus.body.trim(), media: undefined };
  }
  const text =
    (typeof stimulus.body.text === "string" && stimulus.body.text) ||
    (typeof stimulus.body.content === "string" && stimulus.body.content) ||
    (typeof stimulus.body.markdown === "string" && stimulus.body.markdown) ||
    "";
  return { text: text.trim(), media: stimulus.body.media };
}

function buildPublicQuestionAssetUrl(questionId: string, assetId: string): string {
  return `/api/v1/questions/published/${encodeURIComponent(questionId)}/assets/${encodeURIComponent(assetId)}`;
}

function extractMediaFigures(
  media: unknown,
): readonly { readonly assetId: string; readonly alt: string }[] {
  if (!media) return [];
  const rawList = Array.isArray(media)
    ? media
    : typeof media === "object" && Array.isArray((media as Record<string, unknown>).media)
      ? ((media as Record<string, unknown>).media as unknown[])
      : [];

  const figures: { readonly assetId: string; readonly alt: string }[] = [];
  for (const entry of rawList) {
    if (!entry || typeof entry !== "object") continue;
    const item = entry as Record<string, unknown>;
    const rawId =
      typeof item.assetId === "string" && item.assetId
        ? item.assetId
        : item.type === "image" && typeof item.asset_id === "string" && item.asset_id
          ? item.asset_id
          : null;
    if (!rawId) continue;
    const alt =
      typeof item.alt === "string" && item.alt ? item.alt : `Hình ${figures.length + 1}`;
    figures.push({ assetId: rawId, alt });
  }
  return figures;
}

const ITEM_TYPE_LABELS: Readonly<Record<string, string>> = {
  SINGLE_CHOICE: "Trắc nghiệm (Phần I)",
  MULTIPLE_SELECT: "Nhiều lựa chọn",
  CLUSTER_TRUE_FALSE: "Đúng / Sai 4 ý (Phần II)",
  SHORT_NUMERIC: "Trả lời ngắn (Phần III)",
  ESSAY: "Tự luận",
  GROUP_STEM: "Câu hỏi chùm",
};

const DIFFICULTY_LABELS: Readonly<Record<string, string>> = {
  NB: "Nhận biết",
  TH: "Thông hiểu",
  VD: "Vận dụng",
  VDC: "Vận dụng cao",
};

const DIFFICULTY_CHIP: Readonly<Record<string, string>> = {
  NB: "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300",
  TH: "bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300",
  VD: "bg-amber-50 text-amber-700 dark:bg-amber-400/10 dark:text-amber-300",
  VDC: "bg-rose-50 text-rose-700 dark:bg-rose-500/10 dark:text-rose-300",
};

/** Up to five other published questions on the same lesson (or taxonomy node); none when the read fails. */
async function loadRelatedQuestions(question: PublicQuestionRecord): Promise<PublishedQuestionEntry[]> {
  const curriculumNodeId = question.curriculum_node_id ?? null;
  const taxonomyNodeId = curriculumNodeId ? null : (question.primary_taxonomy_node_id ?? null);
  if (!curriculumNodeId && !taxonomyNodeId) return [];
  const page = await fetchPublishedQuestions({ limit: 6, curriculumNodeId, taxonomyNodeId });
  if (page.status !== "ok") return [];
  return page.data.items.filter((q) => q.id !== question.id).slice(0, 5);
}

interface QuestionTopic {
  readonly href: string;
  readonly name: string;
}

interface QuestionPageData {
  readonly payload: PublicQuestionDetailPayload & { readonly shown_version: NonNullable<PublicQuestionDetailPayload["shown_version"]> };
  readonly topic: QuestionTopic | null;
}

/** The question (404 -> `notFound()`, a failure -> 5xx) and the lesson it belongs with, from its real topic nodes. */
/** `/cau-hoi/<slug>-<uuid>` (or a bare uuid, the old links): the id is the uuid at the end; anything else is a 404. */
const loadQuestionPage = cache(async (param: string): Promise<QuestionPageData> => {
  const id = questionIdFromParam(param);
  if (!id) notFound();
  const read = await readPublicJson<PublicQuestionDetailPayload>(`/api/v1/questions/published/${encodeURIComponent(id)}`);
  if (read.status === "not_found") notFound();
  if (read.status === "error") {
    // a malformed id is a 422 from the backend: no such page
    if (read.httpStatus === 422) notFound();
    throw new PublicBackendUnavailableError(`/cau-hoi/${id}`, read.httpStatus);
  }
  const payload = read.data;
  if (!payload?.question?.id || !payload.shown_version) notFound();
  const nodes = {
    curriculumNodeId: payload.question.curriculum_node_id ?? null,
    taxonomyNodeId: payload.question.primary_taxonomy_node_id ?? null,
  };
  let topic: QuestionTopic | null = null;
  if (nodes.curriculumNodeId || nodes.taxonomyNodeId) {
    const [lessons, versions] = await Promise.all([fetchFreeLessons(), fetchCurriculumVersions()]);
    const lesson = lessons.status === "ok" ? lessonForNodes(lessons.data, nodes) : null;
    const node = versions.status === "ok" ? curriculumNodeTitle(versions.data, nodes.curriculumNodeId) : null;
    if (lesson) {
      topic = { href: lessonHref(lesson.slug), name: lesson.title };
    } else if (node) {
      topic = { href: subjectHref(node.version), name: node.node.title };
    }
  }
  return { payload: payload as QuestionPageData["payload"], topic };
});

export async function generateMetadata({ params }: PublicQuestionPageProps): Promise<Metadata> {
  const { id } = await params;
  const { payload } = await loadQuestionPage(id);
  const stemText = payload.shown_version.stem?.text ?? "";
  const rawSnippet = toPlainSnippet(stemText, 110, "Câu hỏi luyện thi THPTQG");
  const snippet = rawSnippet.replace(/\$\$|\\\[|\\\]|\\\(|\\\)|(?<!\\)\$/g, "");
  const hasAnswer = Boolean(payload.correct_answer || payload.solution_summary);
  const title = `${snippet}${hasAnswer ? " — Đáp án & lời giải" : ""} | H2Edu`;
  const description = toPlainSnippet(stemText, 165, "Câu hỏi luyện thi chuẩn THPTQG 2025 trên H2Edu.");
  return {
    title,
    description,
    alternates: { canonical: questionHref(payload.question.id, stemText) },
    openGraph: { title, description, type: "article", locale: "vi_VN", siteName: "H2Edu" },
  };
}

export default async function PublicQuestionPage({ params }: PublicQuestionPageProps) {
  const { id } = await params;
  const { payload, topic } = await loadQuestionPage(id);
  const { question, shown_version: shownVersion } = payload;
  const stemText = shownVersion.stem?.text ?? "";
  // one URL per question: an old /cau-hoi/<uuid> link or an outdated slug is redirected (308) to the readable one
  const canonicalPath = questionHref(question.id, stemText);
  if (`/cau-hoi/${encodeURIComponent(decodeURIComponent(id))}` !== canonicalPath) permanentRedirect(canonicalPath);
  const stemFigures = extractMediaFigures(shownVersion.stem?.media);
  const stimulusContent = extractStimulusContent(payload.stimulus);
  const stimulusFigures = extractMediaFigures(stimulusContent.media);
  const hasStimulus = stimulusContent.text.length > 0 || stimulusFigures.length > 0;
  const options = shownVersion.options ?? [];
  const examFrameworkTags = Array.isArray(question.exam_framework_tags) ? question.exam_framework_tags : [];
  const answerText = formatCorrectAnswer(payload.correct_answer);
  const solution = typeof payload.solution_summary === "string" ? payload.solution_summary.trim() : "";
  const hasPublicAnswer = Boolean(answerText || solution);
  const siteUrl = resolveSiteUrl();
  const questionPath = canonicalPath;
  const canonicalUrl = `${siteUrl}${questionPath}`;
  const heading = toPlainSnippet(stemText, 90, `Câu hỏi ${question.stable_code}`);

  const qaJsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "QAPage",
        url: canonicalUrl,
        mainEntity: {
          "@type": "Question",
          name: heading,
          text: toPlainSnippet(stemText, 500, heading),
          answerCount: hasPublicAnswer ? 1 : 0,
          dateCreated: shownVersion.created_at ?? question.created_at ?? undefined,
          keywords: examFrameworkTags.join(", "),
          url: canonicalUrl,
          ...(hasPublicAnswer
            ? {
                acceptedAnswer: {
                  "@type": "Answer",
                  text: toPlainSnippet(
                    [answerText ? `Đáp án: ${answerText}.` : "", solution].filter(Boolean).join(" "),
                    1500,
                  ),
                  url: `${canonicalUrl}#dap-an`,
                  author: { "@type": "Organization", name: "H2Edu" },
                },
              }
            : {}),
        },
      },
      breadcrumbJsonLd(siteUrl, [
        { name: "Trang chủ", path: "/" },
        { name: "Ngân hàng câu hỏi", path: "/cau-hoi" },
        ...(topic ? [{ name: topic.name, path: topic.href }] : []),
        { name: heading, path: questionPath },
      ]),
    ],
  };

  const related = await loadRelatedQuestions(question);
  const typeLabel = question.exam_framework_tags.includes("DRAG_DROP")
    ? "Kéo thả (Điền từ / Nối bảng)"
    : ITEM_TYPE_LABELS[question.item_type] ?? question.item_type;

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)]">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(qaJsonLd)} />

      <PublicSiteHeader active="cau-hoi" />

      <main data-testid="cau-hoi-seo-main" className="container-x py-6 sm:py-8">
        <nav aria-label="Breadcrumb" className="muted flex flex-wrap items-center gap-1.5 text-xs">
          <Link href="/" className="hover:text-blue-600 hover:underline">
            Trang chủ
          </Link>
          <span aria-hidden>›</span>
          <Link href="/cau-hoi" className="hover:text-blue-600 hover:underline">
            Ngân hàng câu hỏi
          </Link>
          {topic && (
            <>
              <span aria-hidden>›</span>
              <Link href={topic.href} data-testid="cau-hoi-topic-link" className="hover:text-blue-600 hover:underline">
                {topic.name}
              </Link>
            </>
          )}
          <span aria-hidden>›</span>
          <span className="font-semibold text-slate-800 dark:text-slate-100">Câu hỏi</span>
        </nav>

        <div className="mt-4 grid gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
          <div className="min-w-0 space-y-5">
            <article className="card space-y-5 p-5 sm:p-7">
              <div className="space-y-2 border-b border-slate-100 pb-4 dark:border-slate-800">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="chip bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300">
                    {typeLabel}
                  </span>
                  {question.item_type === "SHORT_NUMERIC" && question.exam_framework_tags.includes("ALSO_ESSAY") && (
                    <span className="chip bg-violet-50 text-violet-700 dark:bg-violet-500/10 dark:text-violet-300">
                      + Tự luận
                    </span>
                  )}
                  <span className={`chip ${DIFFICULTY_CHIP[question.difficulty_level] ?? "bg-slate-100 text-slate-700"}`}>
                    Mức độ: {DIFFICULTY_LABELS[question.difficulty_level] ?? question.difficulty_level}
                  </span>
                </div>
                <h1 className="text-xl font-extrabold tracking-tight sm:text-2xl">
                  {topic ? `${topic.name} — Câu hỏi luyện tập` : `Câu hỏi ${question.stable_code}`}
                </h1>
              </div>

              {hasStimulus && (
                <section
                  data-testid="cau-hoi-stimulus"
                  aria-label="Đề dẫn chung"
                  className="rounded-2xl border border-indigo-100 bg-indigo-50/40 p-4 text-sm leading-relaxed dark:border-indigo-500/20 dark:bg-indigo-500/5"
                >
                  <p className="mb-2 text-[11px] font-extrabold uppercase tracking-wider text-indigo-700 dark:text-indigo-300">
                    Đề dẫn chung
                  </p>
                  {stimulusContent.text && <QuestionContent text={stimulusContent.text} kind="stem" />}
                  {stimulusFigures.length > 0 && (
                    <div className="mt-3 flex flex-col gap-3">
                      {stimulusFigures.map((fig) => (
                        <figure
                          key={`stimulus-fig-${fig.assetId}`}
                          className="overflow-hidden rounded-xl border border-slate-200 bg-white p-2"
                        >
                          <img
                            data-testid={`cau-hoi-public-figure-${fig.assetId}`}
                            src={buildPublicQuestionAssetUrl(question.id, fig.assetId)}
                            alt={fig.alt}
                            loading="lazy"
                            className="mx-auto max-h-96 max-w-full object-contain"
                          />
                        </figure>
                      ))}
                    </div>
                  )}
                </section>
              )}

              <section aria-label="Nội dung câu hỏi" className="text-base leading-relaxed">
                <QuestionContent text={stemText} kind="stem" />
                {(() => {
                  const dd = resolveDragDropSpec(payload.shown_version?.stem);
                  return dd ? <DragDropQuestionWidget spec={dd} questionKey={question.id} /> : null;
                })()}
                {stemFigures.length > 0 && (
                  <div className="mt-4 flex flex-col gap-3">
                    {stemFigures.map((fig) => (
                      <figure
                        key={`stem-fig-${fig.assetId}`}
                        className="overflow-hidden rounded-2xl border border-slate-200 bg-white p-3"
                      >
                        <img
                          data-testid={`cau-hoi-public-figure-${fig.assetId}`}
                          src={buildPublicQuestionAssetUrl(question.id, fig.assetId)}
                          alt={fig.alt}
                          loading="lazy"
                          className="mx-auto max-h-96 max-w-full object-contain"
                        />
                        <figcaption className="mt-2 text-center text-xs text-slate-500">{fig.alt}</figcaption>
                      </figure>
                    ))}
                  </div>
                )}
              </section>

              {options.length > 0 && (
                <section aria-label="Các phương án lựa chọn">
                  <ul className="grid gap-2.5 sm:grid-cols-2">
                    {options.map((opt, idx) => {
                      const label = opt.key ?? String.fromCharCode(65 + idx);
                      return (
                        <li
                          key={`${question.id}-opt-${label}-${idx}`}
                          data-testid={`cau-hoi-option-${label}`}
                          className="opt flex items-start gap-2.5"
                        >
                          <span className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-blue-50 text-xs font-extrabold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300">
                            {label}
                          </span>
                          <div className="min-w-0 flex-1 pt-0.5">
                            <QuestionContent text={opt.text ?? ""} kind="option" />
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              )}
            </article>

            {hasPublicAnswer && (
              // in the server HTML (indexable), folded so a reader can try the question first
              <details
                id="dap-an"
                data-testid="cau-hoi-answer-box"
                className="card group scroll-mt-32 border-emerald-200 p-5 sm:p-6 dark:border-emerald-500/30"
              >
                <summary className="flex cursor-pointer list-none items-center justify-between gap-3">
                  <span className="text-base font-extrabold text-emerald-700 dark:text-emerald-300">
                    Đáp án &amp; Hướng dẫn giải
                  </span>
                  <span className="btn btn-emerald btn-sm group-open:hidden">Xem lời giải</span>
                  <span className="muted hidden text-xs font-semibold group-open:inline">Thu gọn ▲</span>
                </summary>
                {answerText && (
                  <div data-testid="cau-hoi-correct-answer" className="mt-4 flex gap-1.5 text-sm">
                    <span className="font-bold">Đáp án:</span>
                    <QuestionContent text={answerText} kind="explanation" />
                  </div>
                )}
                {solution && (
                  <div
                    data-testid="cau-hoi-solution"
                    className="mt-3 space-y-1 rounded-2xl border border-emerald-100 bg-emerald-50/50 p-4 text-sm leading-relaxed dark:border-emerald-500/20 dark:bg-emerald-500/5"
                  >
                    {solution.split("\n").map((line, idx) => (
                      <QuestionContent key={`sol-${idx}`} text={line} kind="explanation" />
                    ))}
                  </div>
                )}
              </details>
            )}

            {related.length > 0 && (
              <section aria-label="Câu hỏi cùng chuyên đề" data-testid="cau-hoi-related" className="card p-5 sm:p-6">
                <h2 className="text-base font-extrabold">Câu hỏi cùng chuyên đề</h2>
                <ul className="mt-3 divide-y divide-slate-100 dark:divide-slate-800">
                  {related.map((r) => (
                    <li key={r.id} className="py-3">
                      <Link href={questionHref(r.id, r.stem_excerpt)} className="group flex items-start gap-3">
                        <span className={`chip mt-0.5 shrink-0 ${DIFFICULTY_CHIP[r.difficulty_level] ?? "bg-slate-100 text-slate-700"}`}>
                          {r.difficulty_level}
                        </span>
                        <span className="line-clamp-2 text-sm group-hover:text-blue-700 dark:group-hover:text-blue-300">
                          <QuestionContent text={r.stem_excerpt || `Câu hỏi ${r.stable_code}`} kind="stem" />
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>

          <aside className="space-y-4 lg:sticky lg:top-32 lg:self-start" aria-label="Luyện tập tương tác trên H2Edu">
            <div className="card p-5">
              <p className="text-xs font-extrabold uppercase tracking-[0.14em] text-blue-600 dark:text-blue-400">Học tiếp</p>
              <h2 className="mt-1 text-base font-extrabold">Ôn lý thuyết và luyện thêm câu cùng dạng</h2>
              <p className="muted mt-1 text-xs leading-relaxed">
                Bài học có lý thuyết đóng khung, phương pháp giải từng bước và các câu hỏi khác cùng dạng.
              </p>
              <div className="mt-4 flex flex-col gap-2">
                <Link href={topic?.href ?? "/hoc-lieu"} data-testid="cau-hoi-cta-hoc-lieu" className="btn btn-primary">
                  {topic ? "Học bài lý thuyết của câu này" : "Mở Kho học liệu"}
                </Link>
                <Link href="/phong-thi/demo-attempt?demo=1" data-testid="cau-hoi-cta-exam" className="btn btn-ghost">
                  Vào phòng thi thử THPTQG
                </Link>
                <Link href="/cau-hoi" className="btn btn-ghost">
                  ← Về ngân hàng câu hỏi
                </Link>
              </div>
            </div>

            {examFrameworkTags.length > 0 && (
              <div className="card p-5">
                <p className="text-[11px] font-extrabold uppercase tracking-wide text-slate-500">Thẻ chuyên đề</p>
                <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Thẻ chuyên đề">
                  {examFrameworkTags.map((tag) => (
                    <span key={tag} className="chip bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                      #{tag}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </aside>
        </div>
      </main>

      <SiteFooter />
    </div>
  );
}
