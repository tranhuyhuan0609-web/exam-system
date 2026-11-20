import type { MetadataRoute } from "next";
import { getBackendBaseUrl } from "@/lib/backend-proxy";

const FALLBACK_STUDY_SLUGS: readonly string[] = [
  "cong-thuc-bayes",
  "xac-suat-co-dieu-kien",
  "cong-thuc-xac-suat-toan-phan",
];

const FALLBACK_SUBJECT_CODES: readonly string[] = [
  "toan-12",
  "toan-11",
  "toan-10",
  "vat-li-12",
  "vat-li-11",
  "vat-li-10",
];

const FALLBACK_QUESTION_IDS: readonly string[] = ["demo-q-bayes-1"];

interface PublicCurriculumVersionSitemapItem {
  readonly code?: string;
  readonly subject_code?: string;
  readonly grade_level?: number | string;
}

interface PublicCurriculumTreeSitemapResponse {
  readonly versions?: readonly PublicCurriculumVersionSitemapItem[];
}

function normalizeSubjectSlug(v: PublicCurriculumVersionSitemapItem): string {
  const subj = String(v.subject_code ?? "").trim().toUpperCase();
  const grade = String(v.grade_level ?? "").trim();
  if ((subj === "MATH" || subj === "TOAN") && grade) return `toan-${grade}`;
  if ((subj === "PHYSICS" || subj === "PHYS" || subj === "VAT_LI") && grade) return `vat-li-${grade}`;
  if ((subj === "CHEMISTRY" || subj === "CHEM" || subj === "HOA_HOC") && grade) return `hoa-hoc-${grade}`;
  if ((subj === "ENGLISH" || subj === "ENG" || subj === "TIENG_ANH") && grade) return `tieng-anh-${grade}`;
  return String(v.code ?? "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

async function fetchPublicCurriculumSlugs(): Promise<string[]> {
  try {
    const res = await fetch(
      `${getBackendBaseUrl()}/api/v1/curriculum/public/tree`,
      buildFetchInit(),
    );
    if (!res.ok) return [];
    const payload = (await res.json()) as PublicCurriculumTreeSitemapResponse;
    if (!Array.isArray(payload.versions)) return [];
    return payload.versions
      .map((v) => normalizeSubjectSlug(v))
      .filter((slug) => slug.length > 0);
  } catch {
    return [];
  }
}

const SITEMAP_PAGE_LIMIT = 500;
const MAX_SITEMAP_PAGES = 10;

interface PublishedContentSitemapItem {
  readonly id?: string;
  readonly slug?: string;
  readonly title?: string;
  readonly content_type?: string;
  readonly access_tier?: string;
  readonly created_at?: string;
  readonly updated_at?: string;
}

interface PublishedQuestionSitemapItem {
  readonly id?: string;
  readonly stable_code?: string;
  readonly item_type?: string;
  readonly difficulty_level?: string;
  readonly created_at?: string;
  readonly updated_at?: string;
}

interface CursorPageResponse<T> {
  readonly items?: readonly T[];
  readonly next_cursor?: string | null;
  readonly has_more?: boolean;
  readonly limit?: number;
}

function buildFetchInit(): RequestInit & { next: { revalidate: number } } {
  return {
    next: { revalidate: 3600 },
    headers: { Accept: "application/json" },
    ...(typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
      ? { signal: AbortSignal.timeout(2500) }
      : {}),
  };
}

async function fetchPaginatedPublicItems<T>(endpointPath: string): Promise<T[]> {
  const baseUrl = getBackendBaseUrl();
  const collected: T[] = [];
  const seenCursors = new Set<string>();
  let cursor: string | null = null;

  for (let page = 0; page < MAX_SITEMAP_PAGES; page += 1) {
    const query = new URLSearchParams({ limit: String(SITEMAP_PAGE_LIMIT) });
    if (cursor) {
      query.set("cursor", cursor);
    }

    try {
      const res = await fetch(`${baseUrl}${endpointPath}?${query.toString()}`, buildFetchInit());
      if (!res.ok) {
        break;
      }

      const payload = (await res.json()) as CursorPageResponse<T>;
      if (!Array.isArray(payload.items)) {
        break;
      }

      collected.push(...payload.items);

      const nextCursor =
        typeof payload.next_cursor === "string" && payload.next_cursor.trim()
          ? payload.next_cursor.trim()
          : null;

      if (!payload.has_more || !nextCursor || seenCursors.has(nextCursor)) {
        break;
      }

      seenCursors.add(nextCursor);
      cursor = nextCursor;
    } catch {
      // Backend offline or unavailable during build/runtime -> return collected items so far
      break;
    }
  }

  return collected;
}

function resolveSiteUrl(): string {
  return (process.env.NEXT_PUBLIC_SITE_URL || process.env.SITE_URL || "https://h2edu.vn").replace(
    /\/+$/,
    "",
  );
}

function parseDateSafe(raw?: string): Date {
  if (!raw) return new Date();
  const parsed = new Date(raw);
  return Number.isNaN(parsed.getTime()) ? new Date() : parsed;
}

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const siteUrl = resolveSiteUrl();
  const entries = new Map<string, MetadataRoute.Sitemap[number]>();
  const now = new Date();

  const register = (entry: MetadataRoute.Sitemap[number]) => {
    if (!entries.has(entry.url)) {
      entries.set(entry.url, entry);
    }
  };

  register({
    url: `${siteUrl}/`,
    lastModified: now,
    changeFrequency: "daily",
    priority: 1,
  });

  register({
    url: `${siteUrl}/hoc-lieu`,
    lastModified: now,
    changeFrequency: "daily",
    priority: 0.9,
  });

  register({
    url: `${siteUrl}/cau-hoi`,
    lastModified: now,
    changeFrequency: "daily",
    priority: 0.9,
  });

  register({
    url: `${siteUrl}/lo-trinh`,
    lastModified: now,
    changeFrequency: "weekly",
    priority: 0.7,
  });

  // Always include core fallback slugs so offline builds emit valid SEO URLs
  for (const slug of FALLBACK_STUDY_SLUGS) {
    register({
      url: `${siteUrl}/hoc-lieu/${encodeURIComponent(slug)}`,
      lastModified: now,
      changeFrequency: "weekly",
      priority: 0.9,
    });
  }

  for (const code of FALLBACK_SUBJECT_CODES) {
    register({
      url: `${siteUrl}/hoc-lieu/mon/${encodeURIComponent(code)}`,
      lastModified: now,
      changeFrequency: "weekly",
      priority: 0.9,
    });
  }

  for (const qId of FALLBACK_QUESTION_IDS) {
    register({
      url: `${siteUrl}/cau-hoi/${encodeURIComponent(qId)}`,
      lastModified: now,
      changeFrequency: "weekly",
      priority: 0.8,
    });
  }

  const [contentItems, questionItems, curriculumSlugs] = await Promise.all([
    fetchPaginatedPublicItems<PublishedContentSitemapItem>("/api/v1/content/published"),
    fetchPaginatedPublicItems<PublishedQuestionSitemapItem>("/api/v1/questions/published"),
    fetchPublicCurriculumSlugs(),
  ]);

  for (const slug of curriculumSlugs) {
    register({
      url: `${siteUrl}/hoc-lieu/mon/${encodeURIComponent(slug)}`,
      lastModified: now,
      changeFrequency: "weekly",
      priority: 0.9,
    });
  }

  for (const item of contentItems) {
    // Anonymous /api/v1/content/by-slug/{slug} only serves FREE content (PRO returns 404 to Googlebot)
    if (typeof item.access_tier !== "string" || item.access_tier.trim().toUpperCase() !== "FREE") {
      continue;
    }
    if (typeof item.slug === "string" && item.slug.trim()) {
      register({
        url: `${siteUrl}/hoc-lieu/${encodeURIComponent(item.slug.trim())}`,
        lastModified: parseDateSafe(item.updated_at ?? item.created_at),
        changeFrequency: "weekly",
        priority: 0.9,
      });
    }
  }

  for (const question of questionItems) {
    if (typeof question.id === "string" && question.id.trim()) {
      register({
        url: `${siteUrl}/cau-hoi/${encodeURIComponent(question.id.trim())}`,
        lastModified: parseDateSafe(question.updated_at ?? question.created_at),
        changeFrequency: "weekly",
        priority: 0.8,
      });
    }
  }

  return Array.from(entries.values());
}
