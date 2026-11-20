import type { Metadata } from "next";
import Link from "next/link";
import React from "react";
import { getBackendBaseUrl } from "@/lib/backend-proxy";

export interface SubjectCurriculumPageProps {
  params: Promise<{ code: string }>;
}

interface CurriculumNodeItem {
  readonly id: string;
  readonly code?: string;
  readonly title: string;
  readonly parent_id?: string | null;
  readonly sort_order?: number;
}

interface CurriculumVersionItem {
  readonly id: string;
  readonly code: string;
  readonly title: string;
  readonly subject_code?: string;
  readonly grade_level?: number | string;
  readonly nodes?: readonly CurriculumNodeItem[];
}

interface PublicCurriculumTreeResponse {
  readonly versions?: readonly CurriculumVersionItem[];
}

interface PublishedContentEntry {
  readonly id: string;
  readonly slug: string;
  readonly title: string;
  readonly content_type: string;
  readonly access_tier: string;
  readonly created_at?: string;
}

interface PublishedContentPageResponse {
  readonly items?: readonly PublishedContentEntry[];
}

interface SubjectPreset {
  readonly slug: string;
  readonly title: string;
  readonly shortLabel: string;
  readonly subjectCode: string;
  readonly gradeLevel: number;
  readonly keywords: readonly string[];
  readonly fallbackNodes: readonly CurriculumNodeItem[];
}

const FALLBACK_SUBJECT_PRESETS: readonly SubjectPreset[] = [
  {
    slug: "toan-12",
    title: "Toán 12 — SGK Kết nối tri thức",
    shortLabel: "Toán 12",
    subjectCode: "MATH",
    gradeLevel: 12,
    keywords: ["toan", "toán", "bayes", "xac-suat", "ham-so", "tich-phan", "12"],
    fallbackNodes: [
      { id: "fb-m12-c1", code: "C01", title: "Chương I. Ứng dụng đạo hàm để khảo sát hàm số", parent_id: null, sort_order: 1 },
      { id: "fb-m12-c1-b1", code: "C01_B01", title: "Bài 1. Tính đơn điệu và cực trị của hàm số", parent_id: "fb-m12-c1", sort_order: 1 },
      { id: "fb-m12-c1-b2", code: "C01_B02", title: "Bài 2. Giá trị lớn nhất và giá trị nhỏ nhất của hàm số", parent_id: "fb-m12-c1", sort_order: 2 },
      { id: "fb-m12-c6", code: "C06", title: "Chương VI. Xác suất có điều kiện và Công thức Bayes", parent_id: null, sort_order: 6 },
      { id: "fb-m12-c6-b1", code: "C06_B01", title: "Bài 18. Xác suất có điều kiện", parent_id: "fb-m12-c6", sort_order: 1 },
      { id: "fb-m12-c6-b2", code: "C06_B02", title: "Bài 19. Công thức xác suất toàn phần và công thức Bayes", parent_id: "fb-m12-c6", sort_order: 2 },
    ],
  },
  {
    slug: "toan-11",
    title: "Toán 11 — SGK Kết nối tri thức",
    shortLabel: "Toán 11",
    subjectCode: "MATH",
    gradeLevel: 11,
    keywords: ["toan", "toán", "luong-giac", "dao-ham", "day-so", "11"],
    fallbackNodes: [
      { id: "fb-m11-c1", code: "C01", title: "Chương I. Hàm số lượng giác và phương trình lượng giác", parent_id: null, sort_order: 1 },
      { id: "fb-m11-c9", code: "C09", title: "Chương IX. Đạo hàm", parent_id: null, sort_order: 9 },
    ],
  },
  {
    slug: "toan-10",
    title: "Toán 10 — SGK Kết nối tri thức",
    shortLabel: "Toán 10",
    subjectCode: "MATH",
    gradeLevel: 10,
    keywords: ["toan", "toán", "menh-de", "vecto", "10"],
    fallbackNodes: [
      { id: "fb-m10-c1", code: "C01", title: "Chương I. Mệnh đề và tập hợp", parent_id: null, sort_order: 1 },
      { id: "fb-m10-c4", code: "C04", title: "Chương IV. Vectơ", parent_id: null, sort_order: 4 },
    ],
  },
  {
    slug: "vat-li-12",
    title: "Vật lí 12 — SGK Kết nối tri thức",
    shortLabel: "Vật lí 12",
    subjectCode: "PHYSICS",
    gradeLevel: 12,
    keywords: ["vat-li", "vật lí", "nhiet", "tu-truong", "hat-nhan", "12"],
    fallbackNodes: [
      { id: "fb-p12-c1", code: "C01", title: "Chương I. Vật lí nhiệt", parent_id: null, sort_order: 1 },
      { id: "fb-p12-c2", code: "C02", title: "Chương II. Khí lí tưởng", parent_id: null, sort_order: 2 },
      { id: "fb-p12-c3", code: "C03", title: "Chương III. Từ trường", parent_id: null, sort_order: 3 },
      { id: "fb-p12-c4", code: "C04", title: "Chương IV. Vật lí hạt nhân", parent_id: null, sort_order: 4 },
    ],
  },
  {
    slug: "vat-li-11",
    title: "Vật lí 11 — SGK Kết nối tri thức",
    shortLabel: "Vật lí 11",
    subjectCode: "PHYSICS",
    gradeLevel: 11,
    keywords: ["vat-li", "vật lí", "dao-dong", "song", "dien-truong", "11"],
    fallbackNodes: [
      { id: "fb-p11-c1", code: "C01", title: "Chương I. Dao động", parent_id: null, sort_order: 1 },
      { id: "fb-p11-c2", code: "C02", title: "Chương II. Sóng", parent_id: null, sort_order: 2 },
    ],
  },
  {
    slug: "vat-li-10",
    title: "Vật lí 10 — SGK Kết nối tri thức",
    shortLabel: "Vật lí 10",
    subjectCode: "PHYSICS",
    gradeLevel: 10,
    keywords: ["vat-li", "vật lí", "dong-hoc", "luc", "nang-luong", "10"],
    fallbackNodes: [
      { id: "fb-p10-c1", code: "C01", title: "Chương I. Mở đầu", parent_id: null, sort_order: 1 },
      { id: "fb-p10-c2", code: "C02", title: "Chương II. Động học", parent_id: null, sort_order: 2 },
    ],
  },
];

function resolveSiteUrl(): string {
  return (process.env.NEXT_PUBLIC_SITE_URL || process.env.SITE_URL || "https://h2edu.vn").replace(
    /\/+$/,
    "",
  );
}

function normalizeSubjectSlug(version: Pick<CurriculumVersionItem, "code" | "subject_code" | "grade_level">): string {
  const subj = String(version.subject_code ?? "").trim().toUpperCase();
  const grade = String(version.grade_level ?? "").trim();
  if ((subj === "MATH" || subj === "TOAN") && grade) return `toan-${grade}`;
  if ((subj === "PHYSICS" || subj === "PHYS" || subj === "VAT_LI") && grade) return `vat-li-${grade}`;
  if ((subj === "CHEMISTRY" || subj === "CHEM" || subj === "HOA_HOC") && grade) return `hoa-hoc-${grade}`;
  if ((subj === "ENGLISH" || subj === "ENG" || subj === "TIENG_ANH") && grade) return `tieng-anh-${grade}`;
  return version.code.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

function buildServerFetchInit(): RequestInit & { next: { revalidate: number } } {
  return {
    next: { revalidate: 300 },
    headers: { Accept: "application/json" },
    ...(typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
      ? { signal: AbortSignal.timeout(2500) }
      : {}),
  };
}

async function fetchPublicCurriculumVersions(): Promise<readonly CurriculumVersionItem[]> {
  try {
    const res = await fetch(
      `${getBackendBaseUrl()}/api/v1/curriculum/public/tree`,
      buildServerFetchInit(),
    );
    if (!res.ok) return [];
    const payload = (await res.json()) as PublicCurriculumTreeResponse;
    return Array.isArray(payload.versions) ? payload.versions : [];
  } catch {
    return [];
  }
}

async function fetchFreeContentItems(): Promise<readonly PublishedContentEntry[]> {
  try {
    const res = await fetch(
      `${getBackendBaseUrl()}/api/v1/content/published?limit=500`,
      buildServerFetchInit(),
    );
    if (!res.ok) return [];
    const payload = (await res.json()) as PublishedContentPageResponse;
    if (!Array.isArray(payload.items)) return [];
    return payload.items.filter(
      (item) =>
        typeof item.slug === "string" &&
        item.slug.trim().length > 0 &&
        typeof item.access_tier === "string" &&
        item.access_tier.trim().toUpperCase() === "FREE",
    );
  } catch {
    return [];
  }
}

interface ResolvedSubjectView {
  readonly slug: string;
  readonly title: string;
  readonly shortLabel: string;
  readonly nodes: readonly CurriculumNodeItem[];
  readonly keywords: readonly string[];
}

function resolveSubjectView(
  requestedCode: string,
  liveVersions: readonly CurriculumVersionItem[],
): ResolvedSubjectView | null {
  const normalizedTarget = requestedCode.trim().toLowerCase();

  const matchedLive = liveVersions.find((v) => {
    const derivedSlug = normalizeSubjectSlug(v);
    const rawCode = v.code.trim().toLowerCase();
    return derivedSlug === normalizedTarget || rawCode === normalizedTarget;
  });

  const matchedPreset = FALLBACK_SUBJECT_PRESETS.find((p) => p.slug === normalizedTarget);

  if (matchedLive) {
    return {
      slug: normalizeSubjectSlug(matchedLive),
      title: matchedLive.title || matchedPreset?.title || matchedLive.code,
      shortLabel: matchedPreset?.shortLabel || matchedLive.title || matchedLive.code,
      nodes:
        Array.isArray(matchedLive.nodes) && matchedLive.nodes.length > 0
          ? matchedLive.nodes
          : (matchedPreset?.fallbackNodes ?? []),
      keywords: matchedPreset?.keywords ?? [normalizedTarget],
    };
  }

  if (matchedPreset) {
    return {
      slug: matchedPreset.slug,
      title: matchedPreset.title,
      shortLabel: matchedPreset.shortLabel,
      nodes: matchedPreset.fallbackNodes,
      keywords: matchedPreset.keywords,
    };
  }

  return null;
}

export async function generateMetadata({
  params,
}: SubjectCurriculumPageProps): Promise<Metadata> {
  const { code } = await params;
  const liveVersions = await fetchPublicCurriculumVersions();
  const subject = resolveSubjectView(code, liveVersions);

  if (!subject) {
    return {
      title: "Không tìm thấy chuyên mục môn học | H2Edu",
      description: "Chuyên mục môn học này chưa được xuất bản trên H2Edu.",
      robots: { index: false, follow: true },
    };
  }

  const title = `${subject.title} — Lý thuyết & Luyện thi THPTQG | H2Edu`;
  const description = `Hệ thống mục lục chương trình ${subject.title}, lý thuyết 5 khối chuẩn SGK, công thức KaTeX và ngân hàng câu hỏi luyện thi miễn phí trên H2Edu.`;

  return {
    title,
    description,
    alternates: { canonical: `/hoc-lieu/mon/${encodeURIComponent(subject.slug)}` },
    openGraph: {
      title,
      description,
      type: "website",
      locale: "vi_VN",
      siteName: "H2Edu",
    },
  };
}

export default async function SubjectCurriculumSeoPage({
  params,
}: SubjectCurriculumPageProps) {
  const { code } = await params;
  const [liveVersions, freeContent] = await Promise.all([
    fetchPublicCurriculumVersions(),
    fetchFreeContentItems(),
  ]);

  const subject = resolveSubjectView(code, liveVersions);

  if (!subject) {
    return (
      <div className="min-h-screen bg-slate-50 text-slate-900">
        <header className="border-b border-slate-200 bg-white">
          <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-3">
            <Link href="/" className="text-base font-extrabold text-slate-900">
              H2Edu
            </Link>
            <Link href="/hoc-lieu" className="text-xs font-bold text-blue-700 hover:underline">
              Kho học liệu →
            </Link>
          </div>
        </header>
        <main className="mx-auto max-w-3xl px-4 py-12">
          <section
            data-testid="mon-not-found"
            className="rounded-3xl border border-slate-200 bg-white p-8 text-center shadow-xs"
          >
            <p className="inline-flex rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-900">
              404 · Không tìm thấy chuyên mục môn học
            </p>
            <h1 className="mt-4 text-2xl font-extrabold text-slate-900">
              Chưa có khung chương trình cho &ldquo;{code}&rdquo;
            </h1>
            <div className="mt-6 flex flex-wrap justify-center gap-3">
              <Link
                href="/hoc-lieu"
                className="rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-800"
              >
                Về Kho học liệu
              </Link>
              <Link
                href="/cau-hoi"
                className="rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-bold text-slate-800 hover:bg-slate-50"
              >
                Mở Ngân hàng câu hỏi
              </Link>
            </div>
          </section>
        </main>
      </div>
    );
  }

  const sortedNodes = [...subject.nodes].sort(
    (a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0),
  );
  const rootChapters = sortedNodes.filter((n) => !n.parent_id);
  const childrenByParent = new Map<string, CurriculumNodeItem[]>();
  for (const node of sortedNodes) {
    if (node.parent_id) {
      const list = childrenByParent.get(node.parent_id) ?? [];
      list.push(node);
      childrenByParent.set(node.parent_id, list);
    }
  }

  const matchedContent = freeContent.filter((item) => {
    const hay = `${item.title} ${item.slug}`.toLowerCase();
    return subject.keywords.some((kw) => hay.includes(kw));
  });
  const displayContent = matchedContent.length > 0 ? matchedContent : freeContent.slice(0, 6);

  const siteUrl = resolveSiteUrl();
  const canonicalUrl = `${siteUrl}/hoc-lieu/mon/${encodeURIComponent(subject.slug)}`;
  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "CollectionPage",
        name: subject.title,
        url: canonicalUrl,
        inLanguage: "vi",
        mainEntity: {
          "@type": "ItemList",
          numberOfItems: rootChapters.length,
          itemListElement: rootChapters.map((ch, idx) => ({
            "@type": "ListItem",
            position: idx + 1,
            name: ch.title,
          })),
        },
      },
      {
        "@type": "BreadcrumbList",
        itemListElement: [
          { "@type": "ListItem", position: 1, name: "Trang chủ", item: `${siteUrl}/` },
          { "@type": "ListItem", position: 2, name: "Kho học liệu", item: `${siteUrl}/hoc-lieu` },
          { "@type": "ListItem", position: 3, name: subject.shortLabel, item: canonicalUrl },
        ],
      },
    ],
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(jsonLd).replace(/</g, "\\u003c"),
        }}
      />

      <header className="border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <Link href="/" className="flex items-center gap-2">
            <span className="text-base font-extrabold tracking-tight text-slate-900">H2Edu</span>
            <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[11px] font-bold text-blue-700">
              Chương trình SGK chuẩn hóa
            </span>
          </Link>
          <nav aria-label="Điều hướng môn học" className="flex items-center gap-4 text-xs font-semibold text-slate-700">
            <Link href="/hoc-lieu" className="hover:text-blue-700">
              Kho học liệu
            </Link>
            <Link href="/cau-hoi" className="hover:text-blue-700">
              Ngân hàng câu hỏi
            </Link>
            <Link href="/phong-thi/demo-attempt?demo=1" className="hover:text-blue-700">
              Phòng thi thử
            </Link>
          </nav>
        </div>
      </header>

      <main data-testid="mon-seo-main" className="mx-auto max-w-5xl space-y-6 px-4 py-8">
        <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
          <Link href="/" className="hover:text-blue-700 hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <Link href="/hoc-lieu" className="hover:text-blue-700 hover:underline">
            Kho học liệu
          </Link>
          <span>/</span>
          <span className="font-semibold text-slate-800">{subject.shortLabel}</span>
        </nav>

        <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <p className="text-xs font-extrabold uppercase tracking-wider text-blue-700">
            Khung chương trình SGK Kết nối tri thức
          </p>
          <h1 className="mt-2 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
            {subject.title}
          </h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-600">
            Mục lục chương và bài học chuẩn Bộ GD&amp;ĐT kèm học liệu miễn phí và bài luyện tập tương tác.
          </p>

          <div className="mt-5 flex flex-wrap gap-2 border-t border-slate-100 pt-4" aria-label="Chuyển nhanh môn học">
            {FALLBACK_SUBJECT_PRESETS.map((preset) => (
              <Link
                key={preset.slug}
                href={`/hoc-lieu/mon/${encodeURIComponent(preset.slug)}`}
                className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                  preset.slug === subject.slug
                    ? "bg-blue-700 text-white"
                    : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                }`}
              >
                {preset.shortLabel}
              </Link>
            ))}
          </div>
        </section>

        <section
          aria-label="Mục lục chương trình SGK"
          data-testid="mon-curriculum-tree"
          className="space-y-3"
        >
          <h2 className="text-lg font-extrabold text-slate-900">
            Mục lục chương &amp; bài học ({rootChapters.length} chương)
          </h2>
          <div className="grid gap-4 md:grid-cols-2">
            {rootChapters.map((chapter) => {
              const lessons = childrenByParent.get(chapter.id) ?? [];
              return (
                <article
                  key={chapter.id}
                  data-testid={`mon-chapter-${chapter.code ?? chapter.id}`}
                  className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
                >
                  <h3 className="text-base font-extrabold text-slate-900">{chapter.title}</h3>
                  {lessons.length > 0 ? (
                    <ul className="mt-3 space-y-1.5 border-t border-slate-100 pt-3 text-sm text-slate-700">
                      {lessons.map((lesson) => (
                        <li key={lesson.id} className="flex items-start gap-2">
                          <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-blue-600" />
                          <span>{lesson.title}</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-2 text-xs text-slate-500">
                      Đang cập nhật chi tiết các bài học và bộ câu hỏi tương ứng.
                    </p>
                  )}
                </article>
              );
            })}
          </div>
        </section>

        {displayContent.length > 0 && (
          <section aria-label="Học liệu miễn phí liên quan" className="space-y-3">
            <h2 className="text-lg font-extrabold text-slate-900">Học liệu miễn phí nổi bật</h2>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {displayContent.map((item) => (
                <article
                  key={item.id}
                  data-testid={`mon-content-card-${item.slug}`}
                  className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-xs transition hover:border-blue-300"
                >
                  <h3 className="text-sm font-extrabold text-slate-900">
                    <Link
                      href={`/hoc-lieu/${encodeURIComponent(item.slug)}`}
                      className="hover:text-blue-700 hover:underline"
                    >
                      {item.title}
                    </Link>
                  </h3>
                  <div className="mt-3 flex items-center justify-between text-xs">
                    <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-bold text-emerald-800">
                      Miễn phí
                    </span>
                    <Link
                      href={`/hoc-lieu/${encodeURIComponent(item.slug)}`}
                      className="font-bold text-blue-700 hover:underline"
                    >
                      Xem bài học →
                    </Link>
                  </div>
                </article>
              ))}
            </div>
          </section>
        )}

        <section className="rounded-3xl border border-blue-200 bg-gradient-to-br from-blue-50 via-white to-indigo-50 p-6 shadow-xs">
          <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
            <div>
              <h2 className="text-lg font-extrabold text-slate-900">
                Luyện đề nhanh {subject.shortLabel} theo cấu trúc THPTQG 2025+
              </h2>
              <p className="mt-1 text-xs text-slate-600">
                Làm bài bấm giờ 3 phần, tự chấm tức thì và lưu câu sai vào sổ tay ôn tập.
              </p>
            </div>
            <div className="flex flex-wrap gap-2.5">
              <Link
                href="/cau-hoi"
                className="inline-flex items-center rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-800"
              >
                Luyện câu hỏi công khai
              </Link>
              <Link
                href="/phong-thi/demo-attempt?demo=1"
                className="inline-flex items-center rounded-xl border border-indigo-200 bg-white px-4 py-2.5 text-sm font-bold text-indigo-800 hover:bg-indigo-50"
              >
                Vào phòng thi thử
              </Link>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
