/**
 * Public SEO pages (/hoc-lieu, /hoc-lieu/mon/[code], /hoc-lieu/[slug], /cau-hoi, /cau-hoi/[id]): server-side reads of
 * the anonymous backend endpoints, and the pure helpers that turn them into the crawlable silo
 * Môn -> Chương -> Bài -> Dạng (lesson) -> Câu hỏi.
 *
 * A read says whether the backend answered 404 (`not_found`: the page calls `notFound()`, a real HTTP 404) or failed
 * (`error`: the page throws, Next answers 5xx and a crawler retries later). Nothing here invents demo content.
 */
import type { CurriculumTreeNode } from "@/components/study-hub/types";
import { getBackendBaseUrl } from "@/lib/backend-proxy";
import {
  BOOK_SERIES,
  bookSeriesOfCode,
  lessonHref,
  paperHref,
  questionHref,
  toLessonPracticeQuestion,
  type LessonNeighbors,
  type LessonPracticeQuestion,
  type PublicPracticePayload,
  type PublishedContentEntry,
  type PublishedQuestionEntry,
} from "@/lib/public-seo-links";

export {
  lessonHref,
  paperHref,
  questionHref,
  type LessonNeighbors,
  type PublishedContentEntry,
  type PublishedQuestionEntry,
};

// --- reads ---------------------------------------------------------------------------------------------------------

export type PublicRead<T> =
  | { readonly status: "ok"; readonly data: T }
  | { readonly status: "not_found" }
  | { readonly status: "error"; readonly httpStatus?: number };

export const PUBLIC_REVALIDATE_SECONDS = 300;

export function resolveSiteUrl(env: Record<string, string | undefined> = process.env): string {
  return (env.NEXT_PUBLIC_SITE_URL || env.SITE_URL || "https://h2edu.vn").replace(/\/+$/, "");
}

export async function readPublicJson<T>(
  path: string,
  { revalidate = PUBLIC_REVALIDATE_SECONDS, timeoutMs = 2500 }: { revalidate?: number; timeoutMs?: number } = {},
): Promise<PublicRead<T>> {
  try {
    const res = await fetch(`${getBackendBaseUrl()}${path}`, {
      next: { revalidate },
      headers: { Accept: "application/json" },
      ...(typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
        ? { signal: AbortSignal.timeout(timeoutMs) }
        : {}),
    } as RequestInit);
    if (res.status === 404) return { status: "not_found" };
    if (!res.ok) return { status: "error", httpStatus: res.status };
    return { status: "ok", data: (await res.json()) as T };
  } catch {
    return { status: "error" };
  }
}

/** Throws for a failed read: the page becomes a 5xx (temporary), never a 200 with made-up content. */
export class PublicBackendUnavailableError extends Error {
  constructor(what: string, httpStatus?: number) {
    super(`public backend unavailable for ${what}${httpStatus ? ` (HTTP ${httpStatus})` : ""}`);
    this.name = "PublicBackendUnavailableError";
  }
}

// --- the public curriculum tree and the published lessons -----------------------------------------------------------

export interface PublicCurriculumNode {
  readonly id: string;
  readonly code?: string;
  readonly title: string;
  readonly parent_id?: string | null;
  readonly sort_order?: number;
}

export interface PublicCurriculumVersion {
  readonly id: string;
  readonly code: string;
  readonly title: string;
  readonly subject_code?: string;
  readonly grade_level?: number | string;
  readonly nodes?: readonly PublicCurriculumNode[];
}

interface Page<T> {
  readonly items?: readonly T[];
  readonly next_cursor?: string | null;
  readonly has_more?: boolean;
}

export async function fetchCurriculumVersions(): Promise<PublicRead<readonly PublicCurriculumVersion[]>> {
  const read = await readPublicJson<{ versions?: readonly PublicCurriculumVersion[] }>(
    "/api/v1/curriculum/public/tree",
  );
  if (read.status !== "ok") return read;
  return { status: "ok", data: Array.isArray(read.data.versions) ? read.data.versions : [] };
}

/** Every published FREE lesson (cursor pages of 500, at most `maxPages`). */
export async function fetchFreeLessons(maxPages = 10): Promise<PublicRead<readonly PublishedContentEntry[]>> {
  const collected: PublishedContentEntry[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < maxPages; page += 1) {
    const qs = new URLSearchParams({ limit: "500" });
    if (cursor) qs.set("cursor", cursor);
    const read: PublicRead<Page<PublishedContentEntry>> = await readPublicJson(`/api/v1/content/published?${qs}`);
    if (read.status !== "ok") return page === 0 ? read : { status: "ok", data: collected };
    for (const item of read.data.items ?? []) {
      if (typeof item.slug === "string" && item.slug.trim() && String(item.access_tier).toUpperCase() === "FREE") {
        collected.push(item);
      }
    }
    cursor = read.data.has_more ? (read.data.next_cursor ?? null) : null;
    if (!cursor) break;
  }
  return { status: "ok", data: collected };
}

const SUBJECT_SLUG_PREFIX: Readonly<Record<string, string>> = {
  MATH: "toan",
  TOAN: "toan",
  PHYSICS: "vat-li",
  PHYS: "vat-li",
  VAT_LI: "vat-li",
  CHEMISTRY: "hoa-hoc",
  CHEM: "hoa-hoc",
  HOA_HOC: "hoa-hoc",
  BIOLOGY: "sinh-hoc",
  SINH_HOC: "sinh-hoc",
  ENGLISH: "tieng-anh",
  ENG: "tieng-anh",
  TIENG_ANH: "tieng-anh",
};

const SUBJECT_LABELS: Readonly<Record<string, string>> = {
  toan: "Toán",
  "vat-li": "Vật lí",
  "hoa-hoc": "Hóa học",
  "sinh-hoc": "Sinh học",
  "tieng-anh": "Tiếng Anh",
};

/** The URL key of a book on /hoc-lieu/mon/[code]: the version code without its series prefix (`toan-12`,
 * `ngu-van-10`), plus `-ctst` / `-canh-dieu` for the other series so the three books of a subject never share a URL. */
export function subjectSlugOf(version: Pick<PublicCurriculumVersion, "code" | "subject_code" | "grade_level">): string {
  const series = bookSeriesOfCode(version.code);
  const prefix = SUBJECT_SLUG_PREFIX[String(version.subject_code ?? "").trim().toUpperCase()];
  const grade = String(version.grade_level ?? "").trim();
  // a known subject keeps the URL it always had (`toan-12`, `hoa-hoc-12`); any other one is named by its code
  const base =
    prefix && grade
      ? `${prefix}-${grade}`
      : version.code
          .trim()
          .toLowerCase()
          .replace(/[^a-z0-9]+/g, "-")
          .replace(/^(kntt|ctst|canh-dieu|cd)-/, "")
          .replace(/^-+|-+$/g, "");
  return series === "kntt" ? base : `${base}-${series}`;
}

export function subjectLabelOf(
  version: Pick<PublicCurriculumVersion, "code" | "subject_code" | "grade_level"> & { readonly title?: string },
): {
  readonly subject: string;
  readonly grade: string;
  readonly short: string;
} {
  const prefix = SUBJECT_SLUG_PREFIX[String(version.subject_code ?? "").trim().toUpperCase()];
  const gradeRaw = String(version.grade_level ?? "").trim();
  // "Ngữ văn 10 - Kết nối tri thức" -> "Ngữ văn" when the subject code has no label of its own
  const fromTitle = (version.title ?? "").split(" - ")[0]!.replace(/\s*\d+\s*$/, "").trim();
  const subject = (prefix && SUBJECT_LABELS[prefix]) || fromTitle || String(version.subject_code ?? version.code);
  const grade = gradeRaw ? `Lớp ${gradeRaw}` : "";
  return { subject, grade, short: gradeRaw ? `${subject} ${gradeRaw}` : subject };
}

export function bookSeriesOf(version: Pick<PublicCurriculumVersion, "code">): string {
  return BOOK_SERIES.find((b) => b.key === bookSeriesOfCode(version.code))?.name ?? "SGK";
}

export function subjectHref(version: PublicCurriculumVersion): string {
  return `/hoc-lieu/mon/${encodeURIComponent(subjectSlugOf(version))}`;
}

export function findVersionBySlug(
  versions: readonly PublicCurriculumVersion[],
  requested: string,
): PublicCurriculumVersion | null {
  const target = requested.trim().toLowerCase();
  return versions.find((v) => subjectSlugOf(v) === target || v.code.trim().toLowerCase() === target) ?? null;
}

export function findVersionOfNode(
  versions: readonly PublicCurriculumVersion[],
  nodeId: string | null | undefined,
): PublicCurriculumVersion | null {
  if (!nodeId) return null;
  return versions.find((v) => (v.nodes ?? []).some((n) => n.id === nodeId)) ?? null;
}

export interface OutlineLesson {
  readonly node: PublicCurriculumNode;
  /** the published lessons filed under this node (a Dạng each, usually), in title order */
  readonly contents: readonly PublishedContentEntry[];
}

export interface OutlineChapter {
  readonly node: PublicCurriculumNode;
  readonly contents: readonly PublishedContentEntry[];
  readonly lessons: readonly OutlineLesson[];
}

function bySortOrder(a: PublicCurriculumNode, b: PublicCurriculumNode): number {
  return (a.sort_order ?? 0) - (b.sort_order ?? 0) || a.title.localeCompare(b.title, "vi");
}

/** Chapters -> lessons of one version, each with the published lessons filed under it (by `curriculum_node_id`). */
export function buildSubjectOutline(
  version: PublicCurriculumVersion,
  contents: readonly PublishedContentEntry[],
): OutlineChapter[] {
  const nodes = [...(version.nodes ?? [])].sort(bySortOrder);
  const byNode = new Map<string, PublishedContentEntry[]>();
  for (const item of contents) {
    if (!item.curriculum_node_id) continue;
    const list = byNode.get(item.curriculum_node_id) ?? [];
    list.push(item);
    byNode.set(item.curriculum_node_id, list);
  }
  for (const list of byNode.values()) list.sort((a, b) => a.title.localeCompare(b.title, "vi"));
  const ids = new Set(nodes.map((n) => n.id));
  return nodes
    .filter((n) => !n.parent_id || !ids.has(n.parent_id))
    .map((chapter) => ({
      node: chapter,
      contents: byNode.get(chapter.id) ?? [],
      lessons: nodes
        .filter((n) => n.parent_id === chapter.id)
        .map((lesson) => ({ node: lesson, contents: byNode.get(lesson.id) ?? [] })),
    }));
}

/** Every published lesson of the version in reading order (chapter, then its lessons): Bài trước / Bài sau. */
export function lessonSequence(outline: readonly OutlineChapter[]): PublishedContentEntry[] {
  const out: PublishedContentEntry[] = [];
  for (const chapter of outline) {
    out.push(...chapter.contents);
    for (const lesson of chapter.lessons) out.push(...lesson.contents);
  }
  return out;
}

export function lessonNeighbors(sequence: readonly PublishedContentEntry[], slug: string): LessonNeighbors {
  const idx = sequence.findIndex((c) => c.slug === slug);
  if (idx < 0) return { previous: null, next: null };
  return { previous: sequence[idx - 1] ?? null, next: sequence[idx + 1] ?? null };
}

const NO_MASTERY = { masteryRatio: 0, answeredCount: 0, standardError: 1 } as const;

function contentLeaf(item: PublishedContentEntry): CurriculumTreeNode {
  return {
    id: `content-${item.id}`,
    slug: item.slug,
    level: "PROBLEM_TYPE",
    code: "Bài học",
    title: item.title,
    mastery: NO_MASTERY,
  };
}

/** The sidebar tree of one subject: Chương -> Bài -> its published lessons. A chapter or lesson node links to its
 * first published lesson; one with none has an empty slug (the sidebar shows it as "chưa có nội dung"). */
export function buildStudyTree(outline: readonly OutlineChapter[]): CurriculumTreeNode[] {
  return outline.map((chapter) => {
    const lessons = chapter.lessons.map<CurriculumTreeNode>((lesson) => ({
      id: lesson.node.id,
      slug: lesson.contents[0]?.slug ?? "",
      level: "LESSON",
      code: lesson.node.code ?? "",
      title: lesson.node.title,
      mastery: NO_MASTERY,
      children: lesson.contents.map(contentLeaf),
    }));
    const first = chapter.contents[0] ?? chapter.lessons.find((l) => l.contents.length > 0)?.contents[0];
    return {
      id: chapter.node.id,
      slug: first?.slug ?? "",
      level: "CHAPTER",
      code: chapter.node.code ?? "",
      title: chapter.node.title,
      mastery: NO_MASTERY,
      children: [...chapter.contents.map(contentLeaf), ...lessons],
    };
  });
}

export function contentNodeId(item: Pick<PublishedContentEntry, "id">): string {
  return `content-${item.id}`;
}

/** The lesson a question belongs with: same topic (taxonomy, the Dạng) node first, as it is the most specific; else
 * the first lesson of the same curriculum lesson node. */
export function lessonForNodes(
  contents: readonly PublishedContentEntry[],
  nodes: { readonly curriculumNodeId?: string | null; readonly taxonomyNodeId?: string | null },
): PublishedContentEntry | null {
  const sorted = [...contents].sort((a, b) => a.title.localeCompare(b.title, "vi"));
  if (nodes.taxonomyNodeId) {
    const exact = sorted.find((c) => c.primary_taxonomy_node_id === nodes.taxonomyNodeId);
    if (exact) return exact;
  }
  if (nodes.curriculumNodeId) {
    return sorted.find((c) => c.curriculum_node_id === nodes.curriculumNodeId) ?? null;
  }
  return null;
}

export function curriculumNodeTitle(
  versions: readonly PublicCurriculumVersion[],
  nodeId: string | null | undefined,
): { readonly version: PublicCurriculumVersion; readonly node: PublicCurriculumNode } | null {
  if (!nodeId) return null;
  for (const version of versions) {
    const node = (version.nodes ?? []).find((n) => n.id === nodeId);
    if (node) return { version, node };
  }
  return null;
}

// --- public questions ----------------------------------------------------------------------------------------------

export interface PublishedQuestionPage {
  readonly items: readonly PublishedQuestionEntry[];
  readonly next_cursor: string | null;
  readonly has_more: boolean;
}

export async function fetchPublishedQuestions(params: {
  readonly limit?: number;
  readonly cursor?: string | null;
  readonly taxonomyNodeId?: string | null;
  readonly curriculumNodeId?: string | null;
  readonly itemType?: string | null;
  readonly difficulty?: string | null;
}): Promise<PublicRead<PublishedQuestionPage>> {
  const qs = new URLSearchParams({ limit: String(params.limit ?? 30) });
  if (params.cursor) qs.set("cursor", params.cursor);
  if (params.taxonomyNodeId) qs.set("taxonomy_node_id", params.taxonomyNodeId);
  if (params.curriculumNodeId) qs.set("curriculum_node_id", params.curriculumNodeId);
  if (params.itemType) qs.set("item_type", params.itemType);
  if (params.difficulty) qs.set("difficulty_level", params.difficulty);
  const read = await readPublicJson<Page<PublishedQuestionEntry>>(`/api/v1/questions/published?${qs}`);
  if (read.status !== "ok") return read;
  return {
    status: "ok",
    data: {
      items: (read.data.items ?? []).filter((q) => typeof q.id === "string" && q.id.trim().length > 0),
      next_cursor: read.data.next_cursor ?? null,
      has_more: Boolean(read.data.has_more),
    },
  };
}

/** Cursor pages of /cau-hoi: `cursor` is this page's, `trail` the cursors of the pages before it (page 1 has none). */
export interface CursorPageLinks {
  readonly previous: { readonly cursor: string | null; readonly trail: readonly string[] } | null;
  readonly next: { readonly cursor: string; readonly trail: readonly string[] } | null;
}

export function cursorPageLinks(
  current: string | null,
  trail: readonly string[],
  nextCursor: string | null,
): CursorPageLinks {
  const previous = current
    ? { cursor: trail.length > 0 ? trail[trail.length - 1]! : null, trail: trail.slice(0, -1) }
    : null;
  const next = nextCursor ? { cursor: nextCursor, trail: current ? [...trail, current] : [...trail] } : null;
  return { previous, next };
}

export function parseTrail(raw: string | undefined): string[] {
  return (raw ?? "")
    .split(",")
    .map((s) => s.trim())
    .filter((s) => s.length > 0 && s.length <= 2048)
    .slice(-50);
}

// --- the public answer of a FREE question ---------------------------------------------------------------------------

export type PublicCorrectAnswer = Readonly<Record<string, unknown>>;

/** The answer key as a reader sees it: "A", "a) Đúng · b) Sai ...", "0,5"... (null when nothing readable). */
export function formatCorrectAnswer(answer: PublicCorrectAnswer | null | undefined): string | null {
  if (!answer || typeof answer !== "object") return null;
  if (typeof answer.correct_option === "string" && answer.correct_option.trim()) return answer.correct_option.trim();
  if (answer.statements && typeof answer.statements === "object") {
    const parts = Object.entries(answer.statements as Record<string, unknown>)
      .filter(([, v]) => typeof v === "boolean")
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([k, v]) => `${k}) ${v ? "Đúng" : "Sai"}`);
    if (parts.length > 0) return parts.join(" · ");
  }
  if (typeof answer.value === "string" || typeof answer.value === "number") {
    return String(answer.value).replace(".", ",");
  }
  if (Array.isArray(answer.drag_drop_answers)) {
    const parts = answer.drag_drop_answers
      .map((v, idx) => (typeof v === "string" || typeof v === "number" ? `(${idx + 1}) ${v}` : null))
      .filter((v): v is string => v !== null);
    if (parts.length > 0) return parts.join(" · ");
  }
  return null;
}

/** Plain text for a meta description / JSON-LD (no markdown marks, no script schemes), cut at `maxLen`. */
export function toPlainSnippet(raw: string, maxLen = 160, fallback = ""): string {
  const cleaned = raw
    .replace(/\\href\{[^}]*\}\{([^}]*)\}/gi, "$1")
    .replace(/javascript\s*:|data\s*:/gi, "")
    .replace(/[#*`>_]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned) return fallback;
  return cleaned.length > maxLen ? `${cleaned.slice(0, maxLen - 3)}...` : cleaned;
}

export function jsonLdScript(data: unknown): { __html: string } {
  return { __html: JSON.stringify(data).replace(/</g, "\\u003c") };
}

export interface BreadcrumbStep {
  readonly name: string;
  readonly path: string;
}

export function breadcrumbJsonLd(siteUrl: string, steps: readonly BreadcrumbStep[]): Record<string, unknown> {
  return {
    "@type": "BreadcrumbList",
    itemListElement: steps.map((step, idx) => ({
      "@type": "ListItem",
      position: idx + 1,
      name: step.name,
      item: `${siteUrl}${step.path}`,
    })),
  };
}

/** Trang chủ / Môn (its subject page) / the lesson; Kho học liệu when the lesson is in no public SGK tree. */
export function lessonBreadcrumbJsonLd(
  siteUrl: string,
  doc: { readonly slug: string; readonly title: string },
  version: PublicCurriculumVersion | null,
): Record<string, unknown> {
  const subjectStep = version
    ? { name: subjectLabelOf(version).short, path: subjectHref(version) }
    : { name: "Kho học liệu", path: "/hoc-lieu" };
  return breadcrumbJsonLd(siteUrl, [
    { name: "Trang chủ", path: "/" },
    subjectStep,
    { name: doc.title, path: lessonHref(doc.slug) },
  ]);
}

// --- the visitor's search -------------------------------------------------------------------------------------------

export interface PublicSearchHit {
  readonly doc_type: "CONTENT" | "QUESTION";
  readonly entity_id: string;
  readonly title: string;
  readonly snippet: string;
  readonly slug: string | null;
  readonly score: number;
}

export interface PublicSearchPage {
  readonly items: readonly PublicSearchHit[];
  readonly total_count: number;
  readonly limit: number;
  readonly offset: number;
  readonly normalized_query: string;
}

export const SEARCH_SUBJECTS: readonly { readonly key: string; readonly label: string }[] = [
  { key: "toan", label: "Toán" },
  { key: "vat-li", label: "Vật lí" },
  { key: "hoa-hoc", label: "Hóa học" },
  { key: "sinh-hoc", label: "Sinh học" },
  { key: "tieng-anh", label: "Tiếng Anh" },
  { key: "ngu-van", label: "Ngữ văn" },
  { key: "lich-su", label: "Lịch sử" },
  { key: "dia-li", label: "Địa lí" },
];

export async function searchPublic(params: {
  readonly q: string;
  readonly docType?: "CONTENT" | "QUESTION" | null;
  readonly subject?: string | null;
  readonly offset?: number;
  readonly limit?: number;
}): Promise<PublicRead<PublicSearchPage>> {
  const qs = new URLSearchParams({ q: params.q, limit: String(params.limit ?? 20), offset: String(params.offset ?? 0) });
  if (params.docType) qs.set("doc_type", params.docType);
  if (params.subject) qs.set("subject", params.subject);
  return readPublicJson<PublicSearchPage>(`/api/v1/search/public?${qs}`, { revalidate: 120 });
}

// --- public practice papers -----------------------------------------------------------------------------------------

export interface PublicPaperEntry {
  readonly id: string;
  readonly slug: string;
  readonly title: string;
  readonly subject_code: string;
  readonly grade_band: string;
  readonly exam_type_code: string;
  readonly question_count: number;
  readonly duration_seconds: number;
  readonly total_points: string | number;
  readonly created_at?: string;
}

export interface PublicPaperItem {
  readonly sequence_order: number;
  readonly section_code: string;
  readonly points: string | number;
  readonly question_id: string;
  readonly item_type: string;
  readonly difficulty_level: string;
  readonly stem: { readonly text?: string; readonly media?: unknown };
  readonly options: readonly { readonly key?: string; readonly text?: string }[];
}

export interface PublicPaperDetail {
  readonly paper: PublicPaperEntry;
  readonly sections: readonly {
    readonly section_code: string;
    readonly item_type: string;
    readonly question_count: number;
    readonly points: string | number;
  }[];
  readonly items: readonly PublicPaperItem[];
}

/** Every public paper (cursor pages of 200, at most `maxPages`). */
export async function fetchPublicPapers(maxPages = 10): Promise<PublicRead<readonly PublicPaperEntry[]>> {
  const collected: PublicPaperEntry[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < maxPages; page += 1) {
    const qs = new URLSearchParams({ limit: "200" });
    if (cursor) qs.set("cursor", cursor);
    const read: PublicRead<Page<PublicPaperEntry>> = await readPublicJson(`/api/v1/assessments/published?${qs}`);
    if (read.status !== "ok") return page === 0 ? read : { status: "ok", data: collected };
    collected.push(...(read.data.items ?? []));
    cursor = read.data.has_more ? (read.data.next_cursor ?? null) : null;
    if (!cursor) break;
  }
  return { status: "ok", data: collected };
}

export function fetchPublicPaper(slugOrId: string): Promise<PublicRead<PublicPaperDetail>> {
  return readPublicJson<PublicPaperDetail>(`/api/v1/assessments/published/${encodeURIComponent(slugOrId)}`);
}

// --- a lesson's practice questions (inline check) -----------------------------------------------------------------

/** The public questions of one topic or lesson with what the inline check needs (stem, options, key, solution) in ONE
 * request (`include_practice=true`, at most 20). Revalidated every 60 s, as an answer page: an assignment opened
 * meanwhile hides the keys again within a minute (the backend withholds them, fail closed). */
export async function fetchPublicPractice(params: {
  readonly limit?: number;
  readonly taxonomyNodeId?: string | null;
  readonly curriculumNodeId?: string | null;
}): Promise<PublicRead<LessonPracticeQuestion[]>> {
  const qs = new URLSearchParams({ limit: String(Math.min(params.limit ?? 10, 20)), include_practice: "true" });
  if (params.taxonomyNodeId) qs.set("taxonomy_node_id", params.taxonomyNodeId);
  else if (params.curriculumNodeId) qs.set("curriculum_node_id", params.curriculumNodeId);
  else return { status: "ok", data: [] };
  const read = await readPublicJson<Page<PublishedQuestionEntry & { readonly practice?: PublicPracticePayload | null }>>(
    `/api/v1/questions/published?${qs}`,
    { revalidate: 60 },
  );
  if (read.status !== "ok") return read;
  return {
    status: "ok",
    data: (read.data.items ?? [])
      .filter((q) => typeof q.id === "string" && q.id.trim().length > 0)
      .map(({ practice, ...entry }) => toLessonPracticeQuestion(entry, practice)),
  };
}

export function durationLabel(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  return minutes >= 60 ? `${Math.floor(minutes / 60)} giờ ${minutes % 60 ? `${minutes % 60} phút` : ""}`.trim()
    : `${minutes} phút`;
}
