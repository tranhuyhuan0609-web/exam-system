import type { Metadata } from "next";
import { notFound } from "next/navigation";
import React, { cache } from "react";
import { StudyHubShell } from "@/components/study-hub/StudyHubShell";
import {
  orderStudyBlocks,
  type StudyBlock,
  type StudyBlockKind,
  type StudyDocumentPayload,
  type TextbookExerciseMeta,
} from "@/components/study-hub/types";
import { cleanLessonTitle, type LessonPracticeQuestion } from "@/lib/public-seo-links";
import {
  bookSeriesOf,
  buildStudyTree,
  buildSubjectOutline,
  contentNodeId,
  fetchCurriculumVersions,
  fetchFreeLessons,
  fetchPublicQuestionDetail,
  fetchPublishedQuestions,
  findVersionOfNode,
  jsonLdScript,
  lessonBreadcrumbJsonLd,
  lessonNeighbors,
  lessonSequence,
  type LessonNeighbors,
  PublicBackendUnavailableError,
  type PublicCurriculumVersion,
  type PublishedContentEntry,
  type PublishedQuestionEntry,
  readPublicJson,
  resolveSiteUrl,
  subjectHref,
  subjectLabelOf,
  toPlainSnippet,
} from "@/lib/public-seo";
import type { UserTier } from "@/lib/ui-state-machine";

export interface StudyDocumentPageProps {
  params: Promise<{ slug: string }>;
  searchParams?: Promise<{ tier?: string; activeAttempt?: string }>;
}

interface BackendContentBlock {
  readonly block_order?: number;
  readonly block_type?: string;
  readonly payload_json?: Record<string, unknown>;
}

export interface BackendContentBySlugResponse {
  readonly item?: {
    readonly id?: string;
    readonly slug?: string;
    readonly content_type?: string;
    readonly access_tier?: string;
    readonly curriculum_node_id?: string | null;
    readonly primary_taxonomy_node_id?: string | null;
  };
  readonly version?: {
    readonly title?: string;
    readonly summary_md?: string | null;
    readonly blocks?: readonly BackendContentBlock[];
  };
  readonly has_pdf?: boolean;
}

const STUDY_BLOCK_KINDS = new Set<StudyBlockKind>([
  "THEORY_SUMMARY",
  "FORMULA_BOX",
  "METHOD_STEPS",
  "TIP_WARNING",
  "WORKED_EXAMPLE",
  "TEXTBOOK_EXERCISE_QA",
]);
const PRACTICE_QUESTIONS = 10;

function parseTier(raw?: string): UserTier {
  if (raw === "STUDENT_PRO" || raw === "TEACHER_PRO" || raw === "SCHOOL_ENTERPRISE") {
    return raw;
  }
  return "FREE";
}

function mapServerBlocks(
  rawBlocks: readonly BackendContentBlock[] | undefined,
  fallbackTitle: string,
): StudyBlock[] {
  if (!Array.isArray(rawBlocks) || rawBlocks.length === 0) return [];
  const mapped: StudyBlock[] = [];

  for (let idx = 0; idx < rawBlocks.length; idx += 1) {
    const b = rawBlocks[idx]!;
    const kind: StudyBlockKind = STUDY_BLOCK_KINDS.has(b.block_type as StudyBlockKind)
      ? (b.block_type as StudyBlockKind)
      : "THEORY_SUMMARY";
    const payload = b.payload_json && typeof b.payload_json === "object" ? b.payload_json : {};
    const title =
      typeof payload.title === "string" && payload.title.trim()
        ? payload.title.trim()
        : typeof payload.heading === "string" && payload.heading.trim()
          ? payload.heading.trim()
          : fallbackTitle;
    const content =
      (typeof payload.problem === "string" && payload.problem) || // TEXTBOOK_EXERCISE_QA: the statement
      (typeof payload.content === "string" && payload.content) ||
      (typeof payload.body_md === "string" && payload.body_md) ||
      (typeof payload.markdown === "string" && payload.markdown) ||
      (typeof payload.text === "string" && payload.text) ||
      (typeof payload.latex === "string" && payload.latex) ||
      (typeof payload.formula === "string" && payload.formula) ||
      (typeof payload.html === "string" && payload.html) ||
      "";
    const rawSteps = Array.isArray(payload.steps) ? payload.steps : payload.solution_steps;
    const steps = Array.isArray(rawSteps)
      ? rawSteps.filter((s: unknown): s is string => typeof s === "string" && s.trim().length > 0)
      : undefined;
    const exercise: TextbookExerciseMeta | undefined =
      kind === "TEXTBOOK_EXERCISE_QA"
        ? {
            bookSeries: String(payload.book_series ?? ""),
            bookKind: String(payload.book_kind ?? "SGK"),
            exerciseLabel: String(payload.exercise_label ?? ""),
            ...(typeof payload.page === "number" ? { page: payload.page } : {}),
            ...(typeof payload.answer === "string" && payload.answer.trim() ? { answer: payload.answer } : {}),
          }
        : undefined;
    const solutionContent =
      (typeof payload.solutionContent === "string" && payload.solutionContent) ||
      (typeof payload.solution_md === "string" && payload.solution_md) ||
      (typeof payload.solution === "string" && payload.solution) ||
      undefined;

    if (!content && (!steps || steps.length === 0)) continue;
    mapped.push({
      id: `ssr-blk-${b.block_order ?? idx}`,
      kind,
      title,
      content,
      ...(steps && steps.length > 0 ? { steps } : {}),
      ...(solutionContent ? { solutionContent } : {}),
      ...(exercise ? { exercise } : {}),
    });
  }

  return orderStudyBlocks(mapped);
}

export interface LessonPageData {
  readonly content: BackendContentBySlugResponse;
  readonly document: StudyDocumentPayload;
  readonly summaryMd: string | null;
  readonly version: PublicCurriculumVersion | null;
  readonly neighbors: LessonNeighbors;
  readonly practiceQuestions: readonly LessonPracticeQuestion[];
}

async function practiceQuestionsFor(item: NonNullable<BackendContentBySlugResponse["item"]>) {
  // the lesson's own Dạng first (its taxonomy node), else the SGK lesson it is filed under
  for (const filter of [
    item.primary_taxonomy_node_id ? { taxonomyNodeId: item.primary_taxonomy_node_id } : null,
    item.curriculum_node_id ? { curriculumNodeId: item.curriculum_node_id } : null,
  ]) {
    if (!filter) continue;
    const read = await fetchPublishedQuestions({ limit: PRACTICE_QUESTIONS, ...filter });
    if (read.status === "ok" && read.data.items.length > 0) return withInlineCheck(read.data.items);
  }
  return [];
}

/** Each practice question with what the inline check needs: its options and, unless it is in an exam open now (the
 * API then gives no answer), its key and solution. A detail that cannot be read leaves the question a plain link. */
async function withInlineCheck(items: readonly PublishedQuestionEntry[]): Promise<LessonPracticeQuestion[]> {
  return Promise.all(
    items.map(async (q): Promise<LessonPracticeQuestion> => {
      if (q.item_type !== "SINGLE_CHOICE") return q;
      const detail = await fetchPublicQuestionDetail(q.id);
      if (detail.status !== "ok") return q;
      const options = (detail.data.shown_version?.options ?? [])
        .filter((o) => typeof o.key === "string" && typeof o.text === "string")
        .map((o) => ({ key: o.key as string, text: o.text as string }));
      const key = detail.data.correct_answer?.correct_option;
      return {
        ...q,
        options,
        correct_option: typeof key === "string" ? key : null,
        solution_summary: detail.data.solution_summary ?? null,
      };
    }),
  );
}

/** Everything the page renders, read once per request (`cache`): the lesson (404 -> `notFound()`, a failure -> 5xx),
 * the real SGK tree of its subject, its neighbours in that tree and the public questions of its topic. */
const loadLessonPage = cache(async (slug: string): Promise<LessonPageData> => {
  const read = await readPublicJson<BackendContentBySlugResponse>(
    `/api/v1/content/by-slug/${encodeURIComponent(slug)}`,
  );
  if (read.status === "not_found") notFound();
  if (read.status === "error") throw new PublicBackendUnavailableError(`/hoc-lieu/${slug}`, read.httpStatus);
  const content = read.data;
  const item = content.item;
  const itemId = item?.id;
  const version = content.version;
  if (!item || !itemId || !version) notFound();

  // the tree and the questions are a page's extras: a failure there leaves the lesson itself readable
  const [versionsRead, lessonsRead, practiceQuestions] = await Promise.all([
    fetchCurriculumVersions(),
    fetchFreeLessons(),
    practiceQuestionsFor(item),
  ]);
  const versions = versionsRead.status === "ok" ? versionsRead.data : [];
  const lessons: readonly PublishedContentEntry[] = lessonsRead.status === "ok" ? lessonsRead.data : [];
  const subject = findVersionOfNode(versions, item.curriculum_node_id);
  const outline = subject ? buildSubjectOutline(subject, lessons) : [];
  const resolvedSlug = item.slug || slug;
  // what a reader sees: no Drive batch code or file extension in the title (the stored title is unchanged)
  const resolvedTitle = cleanLessonTitle((version.title || resolvedSlug).trim());
  const summaryMd = typeof version.summary_md === "string" && version.summary_md.trim() ? version.summary_md : null;

  const blocks = mapServerBlocks(version.blocks, resolvedTitle);
  if (summaryMd && !blocks.some((b) => b.kind === "THEORY_SUMMARY")) {
    blocks.unshift({ id: "ssr-blk-summary", kind: "THEORY_SUMMARY", title: "Tóm tắt lý thuyết", content: summaryMd });
  }
  const labels = subject ? subjectLabelOf(subject) : null;
  const document: StudyDocumentPayload = {
    contentItemId: itemId,
    slug: resolvedSlug,
    title: resolvedTitle,
    subjectLabel: labels?.subject ?? "Học liệu",
    gradeLabel: labels?.grade ?? "",
    bookSeries: subject ? bookSeriesOf(subject) : "SGK",
    requiresProAsset: item.access_tier !== undefined && item.access_tier !== "FREE",
    previewPdfUrl: content.has_pdf ? `/api/v1/content/${encodeURIComponent(itemId)}/preview.pdf` : null,
    rawAssetUrl: null, // fail-closed: never a raw storage link in the SSR DOM
    activeNodeId: contentNodeId({ id: itemId }),
    tree: buildStudyTree(outline),
    blocks,
    practiceItems: [],
    errorNotes: [],
  };
  return {
    content,
    document,
    summaryMd,
    version: subject,
    neighbors: lessonNeighbors(lessonSequence(outline), resolvedSlug),
    practiceQuestions,
  };
});

function buildSeoDescription(doc: StudyDocumentPayload, summaryMd: string | null): string {
  const raw =
    summaryMd?.trim() ||
    doc.blocks.find((b) => b.content.trim().length > 0)?.content ||
    `${doc.title} — ${doc.subjectLabel} ${doc.gradeLabel} (${doc.bookSeries}) kèm công thức, phương pháp giải và bài tập trắc nghiệm H2Edu.`;
  return toPlainSnippet(raw, 165);
}

export async function generateMetadata({ params }: StudyDocumentPageProps): Promise<Metadata> {
  const { slug } = await params;
  const { document: doc, summaryMd } = await loadLessonPage(slug);
  const description = buildSeoDescription(doc, summaryMd);
  const pageTitle = `${doc.title} | H2Edu`;

  return {
    title: pageTitle,
    description,
    alternates: { canonical: `/hoc-lieu/${encodeURIComponent(doc.slug)}` },
    openGraph: { title: pageTitle, description, type: "article", locale: "vi_VN", siteName: "H2Edu" },
  };
}

export default async function StudyDocumentPage({ params, searchParams }: StudyDocumentPageProps) {
  const { slug } = await params;
  const resolvedSearch = searchParams ? await searchParams : {};
  const data = await loadLessonPage(slug);
  const { document: doc, summaryMd, version } = data;
  const siteUrl = resolveSiteUrl();
  const canonicalUrl = `${siteUrl}/hoc-lieu/${encodeURIComponent(doc.slug)}`;
  const labels = version ? subjectLabelOf(version) : null;

  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Article",
        headline: doc.title,
        description: buildSeoDescription(doc, summaryMd),
        inLanguage: "vi",
        url: canonicalUrl,
        mainEntityOfPage: canonicalUrl,
        author: { "@type": "Organization", name: "H2Edu" },
        publisher: { "@type": "Organization", name: "H2Edu" },
        ...(labels ? { about: { "@type": "Thing", name: `${labels.short} - ${doc.bookSeries}` } } : {}),
      },
      lessonBreadcrumbJsonLd(siteUrl, doc, version),
    ],
  };

  return (
    <>
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />
      <StudyHubShell
        slug={slug}
        initialDocument={doc}
        initialSummaryMd={summaryMd}
        initialUserTier={parseTier(resolvedSearch.tier)}
        activeExamAttemptId={resolvedSearch.activeAttempt ?? null}
        practiceQuestions={data.practiceQuestions}
        lessonNeighbors={data.neighbors}
        subjectLink={version ? { href: subjectHref(version), label: labels!.short } : null}
      />
    </>
  );
}
