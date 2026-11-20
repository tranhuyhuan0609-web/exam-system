import type { Metadata } from "next";
import React from "react";
import { StudyHubShell } from "@/components/study-hub/StudyHubShell";
import {
  createDemoStudyDocument,
  type CurriculumTreeNode,
  type StudyBlock,
  type StudyBlockKind,
  type StudyDocumentPayload,
} from "@/components/study-hub/types";
import { getBackendBaseUrl } from "@/lib/backend-proxy";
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

interface BackendContentBySlugResponse {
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
]);

function resolveSiteUrl(): string {
  return (process.env.NEXT_PUBLIC_SITE_URL || process.env.SITE_URL || "https://h2edu.vn").replace(
    /\/+$/,
    "",
  );
}

function parseTier(raw?: string): UserTier {
  if (raw === "STUDENT_PRO" || raw === "TEACHER_PRO" || raw === "SCHOOL_ENTERPRISE") {
    return raw;
  }
  return "FREE";
}

function findMatchingNodeId(
  nodes: readonly CurriculumTreeNode[],
  slug: string,
): string | null {
  for (const node of nodes) {
    if (node.slug === slug) return node.id;
    if (node.children?.length) {
      const hit = findMatchingNodeId(node.children, slug);
      if (hit) return hit;
    }
  }
  return null;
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
      (typeof payload.content === "string" && payload.content) ||
      (typeof payload.body_md === "string" && payload.body_md) ||
      (typeof payload.markdown === "string" && payload.markdown) ||
      (typeof payload.text === "string" && payload.text) ||
      (typeof payload.latex === "string" && payload.latex) ||
      (typeof payload.formula === "string" && payload.formula) ||
      (typeof payload.html === "string" && payload.html) ||
      "";
    const steps = Array.isArray(payload.steps)
      ? payload.steps.filter((s: unknown): s is string => typeof s === "string" && s.trim().length > 0)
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
    });
  }

  return mapped;
}

async function fetchContentBySlugServer(
  slug: string,
): Promise<BackendContentBySlugResponse | null> {
  const endpoint = `${getBackendBaseUrl()}/api/v1/content/by-slug/${encodeURIComponent(slug)}`;
  try {
    const res = await fetch(endpoint, {
      next: { revalidate: 300 },
      headers: { Accept: "application/json" },
      ...(typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
        ? { signal: AbortSignal.timeout(2500) }
        : {}),
    });
    if (!res.ok) return null;
    const data = (await res.json()) as BackendContentBySlugResponse;
    if (!data?.item?.id || !data?.version) return null;
    return data;
  } catch {
    return null;
  }
}

function mapBackendContentToStudyDocument(
  slug: string,
  data: BackendContentBySlugResponse,
): StudyDocumentPayload {
  const base = createDemoStudyDocument(slug);
  const item = data.item!;
  const version = data.version!;
  const resolvedSlug = item.slug || slug;
  const resolvedTitle = (version.title || resolvedSlug).trim();
  const mappedBlocks = mapServerBlocks(version.blocks, resolvedTitle);

  const summaryMd = typeof version.summary_md === "string" ? version.summary_md.trim() : "";
  const finalBlocks: StudyBlock[] = [...mappedBlocks];
  if (summaryMd && !finalBlocks.some((b) => b.kind === "THEORY_SUMMARY")) {
    finalBlocks.unshift({
      id: "ssr-blk-summary",
      kind: "THEORY_SUMMARY",
      title: "Tóm tắt lý thuyết",
      content: summaryMd,
    });
  }

  const matchedNode = findMatchingNodeId(base.tree, resolvedSlug);

  return {
    ...base,
    contentItemId: item.id!,
    slug: resolvedSlug,
    title: resolvedTitle,
    requiresProAsset:
      item.access_tier !== undefined ? item.access_tier !== "FREE" : base.requiresProAsset,
    previewPdfUrl: data.has_pdf
      ? `/api/v1/content/${encodeURIComponent(item.id!)}/preview.pdf`
      : null,
    // Fail-closed: never expose raw storage links in SSR DOM payloads
    rawAssetUrl: null,
    activeNodeId: matchedNode ?? base.activeNodeId,
    ...(finalBlocks.length > 0 ? { blocks: finalBlocks } : {}),
  };
}

function buildSeoDescription(
  doc: StudyDocumentPayload,
  summaryMd?: string | null,
): string {
  const raw =
    (typeof summaryMd === "string" && summaryMd.trim()) ||
    doc.blocks.find((b) => b.content.trim().length > 0)?.content ||
    `${doc.title} — ${doc.subjectLabel} ${doc.gradeLabel} (${doc.bookSeries}) kèm công thức, phương pháp giải và bài tập trắc nghiệm H2Edu.`;
  const cleaned = raw
    .replace(/\\href\{[^}]*\}\{([^}]*)\}/gi, "$1")
    .replace(/javascript\s*:|data\s*:/gi, "")
    .replace(/[#*`>_]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned.length > 165 ? `${cleaned.slice(0, 162)}...` : cleaned;
}

export async function generateMetadata({
  params,
}: StudyDocumentPageProps): Promise<Metadata> {
  const { slug } = await params;
  const backendData = await fetchContentBySlugServer(slug);
  const doc = backendData
    ? mapBackendContentToStudyDocument(slug, backendData)
    : createDemoStudyDocument(slug);
  const description = buildSeoDescription(doc, backendData?.version?.summary_md);
  const pageTitle = `${doc.title} | H2Edu`;
  const canonicalPath = `/hoc-lieu/${encodeURIComponent(doc.slug)}`;

  return {
    title: pageTitle,
    description,
    alternates: {
      canonical: canonicalPath,
    },
    openGraph: {
      title: pageTitle,
      description,
      type: "article",
      locale: "vi_VN",
      siteName: "H2Edu",
    },
  };
}

export default async function StudyDocumentPage({
  params,
  searchParams,
}: StudyDocumentPageProps) {
  const { slug } = await params;
  const resolvedSearch = searchParams ? await searchParams : {};
  const initialUserTier = parseTier(resolvedSearch.tier);

  const backendData = await fetchContentBySlugServer(slug);
  const initialDocument = backendData
    ? mapBackendContentToStudyDocument(slug, backendData)
    : undefined;

  const seoDoc = initialDocument ?? createDemoStudyDocument(slug);
  const summaryMd = backendData?.version?.summary_md ?? null;
  const description = buildSeoDescription(seoDoc, summaryMd);
  const siteUrl = resolveSiteUrl();
  const canonicalUrl = `${siteUrl}/hoc-lieu/${encodeURIComponent(seoDoc.slug)}`;

  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Article",
        headline: seoDoc.title,
        description,
        inLanguage: "vi",
        url: canonicalUrl,
        mainEntityOfPage: canonicalUrl,
        author: {
          "@type": "Organization",
          name: "H2Edu",
        },
        publisher: {
          "@type": "Organization",
          name: "H2Edu",
        },
        about: {
          "@type": "Thing",
          name: `${seoDoc.subjectLabel} ${seoDoc.gradeLabel} - ${seoDoc.bookSeries}`,
        },
      },
      {
        "@type": "BreadcrumbList",
        itemListElement: [
          {
            "@type": "ListItem",
            position: 1,
            name: "Trang chủ",
            item: `${siteUrl}/`,
          },
          {
            "@type": "ListItem",
            position: 2,
            name: seoDoc.subjectLabel,
            item: `${siteUrl}/hoc-lieu/cong-thuc-bayes`,
          },
          {
            "@type": "ListItem",
            position: 3,
            name: seoDoc.title,
            item: canonicalUrl,
          },
        ],
      },
    ],
  };

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(jsonLd).replace(/</g, "\\u003c"),
        }}
      />
      <StudyHubShell
        slug={slug}
        initialDocument={initialDocument}
        initialSummaryMd={summaryMd}
        initialUserTier={initialUserTier}
        activeExamAttemptId={resolvedSearch.activeAttempt ?? null}
      />
    </>
  );
}
