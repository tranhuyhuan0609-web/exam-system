import type { MetadataRoute } from "next";
import { lessonHref, paperHref, questionHref } from "@/lib/public-seo-links";
import { readPublicJson, resolveSiteUrl, subjectSlugOf, type PublicCurriculumVersion } from "@/lib/public-seo";

/**
 * The sitemap, in shards of at most SHARD_SIZE URLs (`/sitemap/<id>.xml`, listed by robots.txt):
 *   0          the indexes and the SGK subject pages
 *   1          the public practice papers
 *   100 + k    the k-th shard of the FREE lessons
 *   1000 + k   the k-th shard of the public questions
 * Lessons and questions are read with the backend's cursor pages; a backend outage leaves a shard short, never
 * filled with made-up URLs (a URL that is not there would be a 404 in the sitemap).
 */

export const SHARD_SIZE = 5000;
const PAGE_LIMIT = 500;
const PAPER_PAGE_LIMIT = 200; // GET /api/v1/assessments/published takes at most 200
const MAX_PAGES = 400; // 200 000 items per kind
const REVALIDATE = 3600;
const CORE = 0;
const PAPERS = 1;
const LESSONS = 100;
const QUESTIONS = 1000;

// the six SGK subject pages are always there (the seeded KNTT tree), whatever the backend answers right now
const CORE_SUBJECT_CODES: readonly string[] = ["toan-12", "toan-11", "toan-10", "vat-li-12", "vat-li-11", "vat-li-10"];

interface CursorPage<T> {
  readonly items?: readonly T[];
  readonly next_cursor?: string | null;
  readonly has_more?: boolean;
}

interface ContentItem {
  readonly slug?: string;
  readonly access_tier?: string;
  readonly created_at?: string;
}

interface QuestionItem {
  readonly id?: string;
  readonly stem_excerpt?: string;
  readonly created_at?: string;
}

interface PaperItem {
  readonly slug?: string;
  readonly created_at?: string;
}

/** Every item of a public cursor-paged list; `pageLimit` is the endpoint's own maximum (a larger one is a 422). */
async function walk<T>(path: string, pageLimit: number = PAGE_LIMIT): Promise<T[]> {
  const collected: T[] = [];
  const seen = new Set<string>();
  let cursor: string | null = null;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const qs = new URLSearchParams({ limit: String(pageLimit) });
    if (cursor) qs.set("cursor", cursor);
    const read: Awaited<ReturnType<typeof readPublicJson<CursorPage<T>>>> = await readPublicJson<CursorPage<T>>(
      `${path}?${qs}`,
      { revalidate: REVALIDATE },
    );
    if (read.status !== "ok" || !Array.isArray(read.data.items)) break;
    collected.push(...read.data.items);
    const next = read.data.has_more && typeof read.data.next_cursor === "string" ? read.data.next_cursor : null;
    if (!next || seen.has(next)) break;
    seen.add(next);
    cursor = next;
  }
  return collected;
}

async function freeLessons(): Promise<ContentItem[]> {
  const items = await walk<ContentItem>("/api/v1/content/published");
  return items.filter(
    (i) => typeof i.slug === "string" && i.slug.trim() && String(i.access_tier ?? "").toUpperCase() === "FREE",
  );
}

async function questions(): Promise<QuestionItem[]> {
  return (await walk<QuestionItem>("/api/v1/questions/published")).filter((q) => typeof q.id === "string" && q.id);
}

function shardCount(total: number): number {
  return Math.max(1, Math.ceil(total / SHARD_SIZE));
}

/** The ids of every shard (also what robots.txt lists). */
export async function sitemapShardIds(): Promise<number[]> {
  const [lessons, qs] = await Promise.all([freeLessons(), questions()]);
  return [
    CORE,
    PAPERS,
    ...Array.from({ length: shardCount(lessons.length) }, (_, k) => LESSONS + k),
    ...Array.from({ length: shardCount(qs.length) }, (_, k) => QUESTIONS + k),
  ];
}

function date(raw?: string): Date {
  const parsed = raw ? new Date(raw) : new Date();
  return Number.isNaN(parsed.getTime()) ? new Date() : parsed;
}

function slice<T>(items: readonly T[], shard: number): readonly T[] {
  return items.slice(shard * SHARD_SIZE, (shard + 1) * SHARD_SIZE);
}

async function coreShard(siteUrl: string): Promise<MetadataRoute.Sitemap> {
  const now = new Date();
  const entries: MetadataRoute.Sitemap = [
    { url: `${siteUrl}/`, lastModified: now, changeFrequency: "daily", priority: 1 },
    { url: `${siteUrl}/hoc-lieu`, lastModified: now, changeFrequency: "daily", priority: 0.9 },
    { url: `${siteUrl}/cau-hoi`, lastModified: now, changeFrequency: "daily", priority: 0.9 },
    { url: `${siteUrl}/de-thi`, lastModified: now, changeFrequency: "daily", priority: 0.8 },
    { url: `${siteUrl}/lo-trinh`, lastModified: now, changeFrequency: "weekly", priority: 0.7 },
  ];
  const tree = await readPublicJson<{ versions?: readonly PublicCurriculumVersion[] }>("/api/v1/curriculum/public/tree", {
    revalidate: REVALIDATE,
  });
  const slugs = new Set(CORE_SUBJECT_CODES);
  if (tree.status === "ok") for (const v of tree.data.versions ?? []) slugs.add(subjectSlugOf(v));
  for (const slug of slugs) {
    entries.push({
      url: `${siteUrl}/hoc-lieu/mon/${encodeURIComponent(slug)}`,
      lastModified: now,
      changeFrequency: "weekly",
      priority: 0.9,
    });
  }
  return entries;
}

/** The entries of one shard. */
export async function sitemapShard(id: number): Promise<MetadataRoute.Sitemap> {
  const siteUrl = resolveSiteUrl();
  const shard = Number(id);
  if (shard === CORE) return coreShard(siteUrl);
  if (shard === PAPERS) {
    const papers = await walk<PaperItem>("/api/v1/assessments/published", PAPER_PAGE_LIMIT);
    return papers
      .filter((p) => typeof p.slug === "string" && p.slug)
      .map((p) => ({
        url: `${siteUrl}${paperHref(p.slug!)}`,
        lastModified: date(p.created_at),
        changeFrequency: "monthly" as const,
        priority: 0.7,
      }));
  }
  if (shard >= QUESTIONS) {
    return slice(await questions(), shard - QUESTIONS).map((q) => ({
      url: `${siteUrl}${questionHref(q.id!, q.stem_excerpt)}`,
      lastModified: date(q.created_at),
      changeFrequency: "weekly" as const,
      priority: 0.8,
    }));
  }
  if (shard >= LESSONS) {
    return slice(await freeLessons(), shard - LESSONS).map((i) => ({
      url: `${siteUrl}${lessonHref(i.slug!.trim())}`,
      lastModified: date(i.created_at),
      changeFrequency: "weekly" as const,
      priority: 0.9,
    }));
  }
  return [];
}
