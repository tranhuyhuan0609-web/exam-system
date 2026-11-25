import type { Metadata } from "next";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import React, { cache } from "react";
import { DragDropQuestionWidget } from "@/components/workspace/DragDropQuestionWidget";
import { resolveDragDropSpec } from "@/components/workspace/drag-drop-spec";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { questionHref, questionIdFromParam } from "@/lib/public-seo-links";
import {
  breadcrumbJsonLd,
  curriculumNodeTitle,
  fetchCurriculumVersions,
  fetchFreeLessons,
  formatCorrectAnswer,
  jsonLdScript,
  lessonForNodes,
  lessonHref,
  type PublicCorrectAnswer,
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

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(qaJsonLd)} />

      <header className="border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <Link href="/" className="flex items-center gap-2">
            <span className="text-base font-extrabold tracking-tight text-slate-900">H2Edu</span>
            <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[11px] font-bold text-blue-700">
              Ngân hàng câu hỏi chuẩn hóa
            </span>
          </Link>
          <nav aria-label="Điều hướng câu hỏi" className="flex items-center gap-4 text-xs font-semibold text-slate-700">
            <Link href="/cau-hoi" className="hover:text-blue-700">
              Ngân hàng câu hỏi
            </Link>
            <Link href="/hoc-lieu" className="hover:text-blue-700">
              Kho học liệu
            </Link>
            {topic && (
              <Link href={topic.href} className="hover:text-blue-700">
                Lý thuyết chuyên đề
              </Link>
            )}
          </nav>
        </div>
      </header>

      <main data-testid="cau-hoi-seo-main" className="mx-auto max-w-4xl space-y-6 px-4 py-8">
        <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
          <Link href="/" className="hover:text-blue-700 hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <Link href="/cau-hoi" className="hover:text-blue-700 hover:underline">
            Ngân hàng câu hỏi
          </Link>
          {topic && (
            <>
              <span>/</span>
              <Link href={topic.href} data-testid="cau-hoi-topic-link" className="hover:text-blue-700 hover:underline">
                {topic.name}
              </Link>
            </>
          )}
          <span>/</span>
          <span className="font-mono font-semibold text-slate-800">{question.stable_code}</span>
        </nav>

        <article className="space-y-5 rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-bold text-indigo-900">
                  {question.exam_framework_tags.includes("DRAG_DROP")
                    ? "Kéo thả (Điền từ / Nối bảng)"
                    : ITEM_TYPE_LABELS[question.item_type] ?? question.item_type}
                </span>
                {question.item_type === "SHORT_NUMERIC" && question.exam_framework_tags.includes("ALSO_ESSAY") && (
                  <span className="rounded-full bg-violet-100 px-2.5 py-0.5 text-xs font-bold text-violet-900">
                    + Tự luận
                  </span>
                )}
                <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-bold text-blue-800">
                  Mức độ: {DIFFICULTY_LABELS[question.difficulty_level] ?? question.difficulty_level}
                </span>
              </div>
              <h1 className="pt-1 text-xl font-extrabold tracking-tight text-slate-900 sm:text-2xl">
                {topic ? `${topic.name} — Câu hỏi luyện tập` : `Câu hỏi ${question.stable_code}`}
              </h1>
            </div>

            {examFrameworkTags.length > 0 && (
              <div className="flex flex-wrap gap-1.5" aria-label="Thẻ chuyên đề">
                {examFrameworkTags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-semibold text-slate-700"
                  >
                    #{tag}
                  </span>
                ))}
              </div>
            )}
          </div>

          {hasStimulus && (
            <section
              data-testid="cau-hoi-stimulus"
              aria-label="Đề dẫn chung"
              className="rounded-2xl border border-indigo-100 bg-indigo-50/40 p-4 text-sm leading-relaxed text-slate-800"
            >
              <p className="mb-2 text-[11px] font-extrabold uppercase tracking-wider text-indigo-800">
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

          <section aria-label="Nội dung câu hỏi" className="text-base leading-relaxed text-slate-900">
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
                    className="overflow-hidden rounded-2xl border border-slate-200 bg-slate-50/50 p-3"
                  >
                    <img
                      data-testid={`cau-hoi-public-figure-${fig.assetId}`}
                      src={buildPublicQuestionAssetUrl(question.id, fig.assetId)}
                      alt={fig.alt}
                      loading="lazy"
                      className="mx-auto max-h-96 max-w-full object-contain"
                    />
                    <figcaption className="mt-2 text-center text-xs text-slate-500">
                      {fig.alt}
                    </figcaption>
                  </figure>
                ))}
              </div>
            )}
          </section>

          {options.length > 0 && (
            <section aria-label="Các phương án lựa chọn">
              <ul className="grid gap-3 sm:grid-cols-2">
                {options.map((opt, idx) => {
                  const label = opt.key ?? String.fromCharCode(65 + idx);
                  return (
                    <li
                      key={`${question.id}-opt-${label}-${idx}`}
                      data-testid={`cau-hoi-option-${label}`}
                      className="flex items-start gap-2.5 rounded-2xl border border-slate-200 bg-slate-50/70 px-4 py-3 text-sm text-slate-800"
                    >
                      <span className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-white font-bold text-indigo-800 ring-1 ring-slate-300">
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
            className="group rounded-3xl border border-emerald-200 bg-white p-6 shadow-xs sm:p-7"
          >
            <summary className="cursor-pointer list-none text-base font-extrabold text-emerald-900">
              Đáp án &amp; Hướng dẫn giải
              <span className="ml-2 text-xs font-semibold text-emerald-700 group-open:hidden">(bấm để xem)</span>
            </summary>
            {answerText && (
              <div data-testid="cau-hoi-correct-answer" className="mt-4 flex gap-1.5 text-sm text-slate-900">
                <span className="font-bold">Đáp án:</span>
                <QuestionContent text={answerText} kind="explanation" />
              </div>
            )}
            {solution && (
              <div
                data-testid="cau-hoi-solution"
                className="mt-3 space-y-1 rounded-2xl border border-emerald-100 bg-emerald-50/50 p-4 text-sm leading-relaxed text-slate-800"
              >
                {solution.split("\n").map((line, idx) => (
                  <QuestionContent key={`sol-${idx}`} text={line} kind="explanation" />
                ))}
              </div>
            )}
          </details>
        )}

        {/* Conversion CTA funnel into H2Edu Study Hub & Exam Room */}
        <section
          aria-label="Luyện tập tương tác trên H2Edu"
          className="rounded-3xl border border-blue-200 bg-gradient-to-br from-blue-50 via-white to-indigo-50 p-6 shadow-xs sm:p-7"
        >
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-center">
            <div className="max-w-xl">
              <p className="text-xs font-extrabold uppercase tracking-wider text-blue-700">
                Giải thích từng bước &amp; Luyện tập tương tác
              </p>
              <h2 className="mt-1 text-lg font-extrabold text-slate-900">
                Ôn lại lý thuyết và luyện thêm câu cùng chuyên đề?
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                Mở bài học để xem lý thuyết đóng khung, phương pháp giải từng bước và các câu hỏi khác cùng dạng.
              </p>
            </div>
            <div className="flex flex-wrap gap-2.5">
              <Link
                href={topic?.href ?? "/hoc-lieu"}
                data-testid="cau-hoi-cta-hoc-lieu"
                className="inline-flex items-center rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white shadow-xs transition hover:bg-blue-800"
              >
                {topic ? "Học bài lý thuyết của câu này" : "Mở Kho học liệu"}
              </Link>
              <Link
                href="/phong-thi/demo-attempt?demo=1"
                data-testid="cau-hoi-cta-exam"
                className="inline-flex items-center rounded-xl border border-indigo-200 bg-white px-4 py-2.5 text-sm font-bold text-indigo-800 transition hover:bg-indigo-50"
              >
                Vào phòng thi thử THPTQG
              </Link>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
