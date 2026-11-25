/**
 * Pure, browser-safe URL helpers and shared DTO types for public SEO pages.
 * Separated from `public-seo.ts` so Client Components never pull server-only `node:net` via `backend-proxy.ts`.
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

export function lessonHref(slug: string): string {
  return `/hoc-lieu/${encodeURIComponent(slug)}`;
}

export function questionHref(id: string): string {
  return `/cau-hoi/${encodeURIComponent(id)}`;
}

