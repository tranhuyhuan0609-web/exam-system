/**
 * Pure, browser-safe URL helpers and shared DTO types for public SEO pages.
 * Separated from `public-seo.ts` so Client Components never pull server-only `node:net` via `backend-proxy.ts`:
 * nothing here imports a module, so a `"use client"` file may import it freely.
 */

export interface PublishedContentEntry {
  readonly id: string;
  readonly slug: string;
  readonly title: string;
  readonly content_type: string;
  readonly access_tier: string;
  readonly created_at?: string;
  readonly curriculum_node_id?: string | null;
  readonly primary_taxonomy_node_id?: string | null;
}

export interface LessonNeighbors {
  readonly previous: PublishedContentEntry | null;
  readonly next: PublishedContentEntry | null;
}

export interface PublishedQuestionEntry {
  readonly id: string;
  readonly stable_code: string;
  readonly item_type: string;
  readonly difficulty_level: string;
  readonly created_at?: string;
  readonly stem_excerpt?: string;
  readonly primary_taxonomy_node_id?: string | null;
  readonly curriculum_node_id?: string | null;
}

/** A practice question of a lesson with what the inline check needs (from the public detail; no answer while the
 * question is in an open exam). */
export interface LessonPracticeQuestion extends PublishedQuestionEntry {
  /** the full stem (the list gives only its start) */
  readonly stem_text?: string;
  readonly options?: readonly { readonly key: string; readonly text: string }[];
  readonly correct_option?: string | null; // SINGLE_CHOICE
  readonly correct_value?: string | null; // SHORT_NUMERIC
  readonly correct_statements?: Readonly<Partial<Record<"a" | "b" | "c" | "d", boolean>>> | null; // CLUSTER_TRUE_FALSE
  readonly solution_summary?: string | null;
}

/** The `practice` part of a `/questions/published?include_practice=true` entry (null keys while an exam is open). */
export interface PublicPracticePayload {
  readonly stem?: { readonly text?: unknown } | null;
  readonly options?: readonly { readonly key?: unknown; readonly text?: unknown }[] | null;
  readonly correct_answer?: {
    readonly correct_option?: unknown;
    readonly value?: unknown;
    readonly statements?: unknown;
  } | null;
  readonly solution_summary?: unknown;
}

/** A list entry and its practice payload as the inline check reads it; anything malformed is left out (the
 * question then stays a plain link to its page). */
export function toLessonPracticeQuestion(
  entry: PublishedQuestionEntry,
  practice: PublicPracticePayload | null | undefined,
): LessonPracticeQuestion {
  if (!practice) return entry;
  const options = (practice.options ?? [])
    .filter((o) => typeof o.key === "string" && typeof o.text === "string")
    .map((o) => ({ key: o.key as string, text: o.text as string }));
  const key = practice.correct_answer ?? null;
  const rawStatements = key?.statements;
  const statements =
    rawStatements && typeof rawStatements === "object" && !Array.isArray(rawStatements)
      ? Object.fromEntries(
          Object.entries(rawStatements as Record<string, unknown>).filter(
            ([k, v]) => ["a", "b", "c", "d"].includes(k) && typeof v === "boolean",
          ),
        )
      : null;
  const value = key?.value;
  return {
    ...entry,
    ...(typeof practice.stem?.text === "string" && practice.stem.text.trim() ? { stem_text: practice.stem.text } : {}),
    options,
    correct_option: typeof key?.correct_option === "string" ? key.correct_option : null,
    correct_value: typeof value === "string" || typeof value === "number" ? String(value) : null,
    correct_statements: statements && Object.keys(statements).length === 4 ? statements : null,
    solution_summary: typeof practice.solution_summary === "string" ? practice.solution_summary : null,
  };
}

// --- slugs ---------------------------------------------------------------------------------------------------------

/** ASCII URL slug of Vietnamese text (`Cho hàm số $y=x^2$` -> `cho-ham-so-y-x-2`), at most `maxWords` words. */
export function vietnameseSlug(raw: string, maxWords = 10): string {
  const text = raw
    // keep the symbols of a formula (`y-x-3-3x` is what people search), drop the TeX commands and delimiters
    .replace(/\\[a-zA-Z]+/g, " ")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D")
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase();
  return text
    .split(/[^a-z0-9]+/)
    .filter(Boolean)
    .slice(0, maxWords)
    .join("-")
    .slice(0, 80)
    .replace(/-+$/g, "");
}

const UUID_TAIL = /([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i;

/** `/cau-hoi/<slug>-<uuid>`: readable, and the full id keeps it resolvable (old `/cau-hoi/<uuid>` links redirect). */
export function questionHref(id: string, text?: string | null): string {
  const slug = text ? vietnameseSlug(text) : "";
  return `/cau-hoi/${encodeURIComponent(slug ? `${slug}-${id}` : id)}`;
}

/** The question id of a `/cau-hoi/[param]` path segment (`<slug>-<uuid>` or a bare uuid), or null. */
export function questionIdFromParam(param: string): string | null {
  const decoded = (() => {
    try {
      return decodeURIComponent(param);
    } catch {
      return param;
    }
  })();
  const match = UUID_TAIL.exec(decoded.trim());
  return match ? match[1]!.toLowerCase() : null;
}

export function lessonHref(slug: string): string {
  return `/hoc-lieu/${encodeURIComponent(slug)}`;
}

export function paperHref(slug: string): string {
  return `/de-thi/${encodeURIComponent(slug)}`;
}

/** A public paper slug (`de-trac-nghiem-toan-10-de-so-1`) as opposed to a class share code (`AB12CD34`). */
export function isPublicPaperSlug(code: string): boolean {
  return /^[a-z0-9]+(?:-[a-z0-9]+)+$/.test(code) && code.length >= 8 && code.length <= 160;
}

export function searchHref(query: { readonly q?: string; readonly loai?: string; readonly mon?: string }): string {
  const params = new URLSearchParams();
  if (query.q) params.set("q", query.q);
  if (query.loai) params.set("loai", query.loai);
  if (query.mon) params.set("mon", query.mon);
  const qs = params.toString();
  return qs ? `/tim-kiem?${qs}` : "/tim-kiem";
}

// --- book series ---------------------------------------------------------------------------------------------------

export type BookSeriesKey = "kntt" | "ctst" | "canh-dieu";

export const BOOK_SERIES: readonly { readonly key: BookSeriesKey; readonly name: string; readonly short: string }[] = [
  { key: "kntt", name: "Kết nối tri thức", short: "KNTT" },
  { key: "ctst", name: "Chân trời sáng tạo", short: "CTST" },
  { key: "canh-dieu", name: "Cánh diều", short: "Cánh diều" },
];

/** The series of a curriculum version code (`kntt-toan-10`, `ctst-toan-10`, `canh-dieu-toan-10`). */
export function bookSeriesOfCode(code: string): BookSeriesKey {
  const lower = code.toLowerCase();
  if (lower.startsWith("ctst")) return "ctst";
  if (lower.startsWith("canh-dieu") || lower.startsWith("cd-")) return "canh-dieu";
  return "kntt";
}

export const TEXTBOOK_SERIES_NAMES: Readonly<Record<string, string>> = {
  KNTT: "Kết nối tri thức",
  CTST: "Chân trời sáng tạo",
  CANH_DIEU: "Cánh diều",
};

// --- readable titles -----------------------------------------------------------------------------------------------

/** A lesson title as a reader should see it: no file extension, no leading Drive batch code (`TO 24-ĐỢT 1-`,
 * `[DE-12]`), no underscores. The stored title is left untouched; this is display only. */
export function cleanLessonTitle(raw: string): string {
  let title = (raw || "").trim();
  title = title.replace(/\.(pdf|docx?|pptx?|xlsx?)$/i, "");
  title = title.replace(/^\[[^\]]{1,24}\]\s*/, "");
  // a leading run of two or more upper-case / digit codes joined by hyphens ("TO 24-ĐỢT 1-", "HK1-2024-"); a single
  // one ("CHƯƠNG 1 - Hàm số") is part of the title and stays
  title = title.replace(/^(?:[\p{Lu}\d]{1,8}(?:\s+[\p{Lu}\d]{1,8})?\s*-\s*){2,4}(?=\p{L})/u, "");
  title = title.replace(/_+/g, " ").replace(/\s{2,}/g, " ").trim();
  return title || (raw || "").trim();
}

/** A text cut at an arbitrary length (a search snippet) made safe for KaTeX: an unclosed `$` / `$$` span at the end
 * is dropped, with an ellipsis. */
export function balancedMathSnippet(raw: string): string {
  let text = (raw || "").trim();
  const dollars = (text.match(/(?<!\\)\$/g) ?? []).length;
  if (dollars % 2 === 1) {
    text = text.slice(0, text.lastIndexOf("$")).replace(/\$+$/, "").trimEnd() + " …";
  }
  return text;
}
