import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import React, { cache } from "react";
import {
  breadcrumbJsonLd,
  buildSubjectOutline,
  fetchCurriculumVersions,
  fetchFreeLessons,
  findVersionBySlug,
  jsonLdScript,
  lessonHref,
  type OutlineChapter,
  PublicBackendUnavailableError,
  type PublicCurriculumVersion,
  resolveSiteUrl,
  subjectHref,
  subjectLabelOf,
  subjectSlugOf,
} from "@/lib/public-seo";

export interface SubjectCurriculumPageProps {
  params: Promise<{ code: string }>;
}

interface SubjectPageData {
  readonly version: PublicCurriculumVersion;
  readonly versions: readonly PublicCurriculumVersion[];
  readonly outline: readonly OutlineChapter[];
}

/** The subject's real SGK tree and its published lessons. Unknown subject -> `notFound()` (HTTP 404); the tree
 * unreadable -> an error (5xx, temporary). The lessons are an extra: unreadable, the outline still shows. */
const loadSubjectPage = cache(async (code: string): Promise<SubjectPageData> => {
  const [versionsRead, lessonsRead] = await Promise.all([fetchCurriculumVersions(), fetchFreeLessons()]);
  if (versionsRead.status !== "ok") {
    throw new PublicBackendUnavailableError(`/hoc-lieu/mon/${code}`);
  }
  const version = findVersionBySlug(versionsRead.data, code);
  if (!version) notFound();
  const lessons = lessonsRead.status === "ok" ? lessonsRead.data : [];
  return { version, versions: versionsRead.data, outline: buildSubjectOutline(version, lessons) };
});

export async function generateMetadata({ params }: SubjectCurriculumPageProps): Promise<Metadata> {
  const { code } = await params;
  const { version } = await loadSubjectPage(code);
  const title = `${version.title} — Lý thuyết & Luyện thi THPTQG | H2Edu`;
  const description = `Hệ thống mục lục chương trình ${version.title}, lý thuyết chuẩn SGK, công thức KaTeX và ngân hàng câu hỏi luyện thi miễn phí trên H2Edu.`;
  return {
    title,
    description,
    alternates: { canonical: subjectHref(version) },
    openGraph: { title, description, type: "website", locale: "vi_VN", siteName: "H2Edu" },
  };
}

export default async function SubjectCurriculumSeoPage({ params }: SubjectCurriculumPageProps) {
  const { code } = await params;
  const { version, versions, outline } = await loadSubjectPage(code);
  const labels = subjectLabelOf(version);
  const siteUrl = resolveSiteUrl();
  const canonicalUrl = `${siteUrl}${subjectHref(version)}`;
  const lessonCount = outline.reduce(
    (sum, ch) => sum + ch.contents.length + ch.lessons.reduce((s, l) => s + l.contents.length, 0),
    0,
  );

  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "CollectionPage",
        name: version.title,
        url: canonicalUrl,
        inLanguage: "vi",
        mainEntity: {
          "@type": "ItemList",
          numberOfItems: outline.length,
          itemListElement: outline.map((ch, idx) => ({
            "@type": "ListItem",
            position: idx + 1,
            name: ch.node.title,
          })),
        },
      },
      breadcrumbJsonLd(siteUrl, [
        { name: "Trang chủ", path: "/" },
        { name: "Kho học liệu", path: "/hoc-lieu" },
        { name: labels.short, path: subjectHref(version) },
      ]),
    ],
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />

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
          <span className="font-semibold text-slate-800">{labels.short}</span>
        </nav>

        <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <p className="text-xs font-extrabold uppercase tracking-wider text-blue-700">Khung chương trình SGK</p>
          <h1 className="mt-2 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">{version.title}</h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-600">
            {outline.length} chương · {lessonCount} bài học miễn phí kèm câu hỏi luyện tập theo từng dạng.
          </p>

          <div className="mt-5 flex flex-wrap gap-2 border-t border-slate-100 pt-4" aria-label="Chuyển nhanh môn học">
            {versions.map((v) => {
              const slug = subjectSlugOf(v);
              return (
                <Link
                  key={v.id}
                  href={subjectHref(v)}
                  className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                    slug === subjectSlugOf(version)
                      ? "bg-blue-700 text-white"
                      : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  {subjectLabelOf(v).short}
                </Link>
              );
            })}
          </div>
        </section>

        <section aria-label="Mục lục chương trình SGK" data-testid="mon-curriculum-tree" className="space-y-3">
          <h2 className="text-lg font-extrabold text-slate-900">Mục lục chương &amp; bài học ({outline.length} chương)</h2>
          <div className="grid gap-4 md:grid-cols-2">
            {outline.map((chapter) => (
              <article
                key={chapter.node.id}
                data-testid={`mon-chapter-${chapter.node.code ?? chapter.node.id}`}
                className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
              >
                <h3 className="text-base font-extrabold text-slate-900">{chapter.node.title}</h3>
                {chapter.contents.length > 0 && (
                  <ul className="mt-2 space-y-1 text-sm">
                    {chapter.contents.map((item) => (
                      <li key={item.id}>
                        <Link href={lessonHref(item.slug)} className="text-blue-700 hover:underline">
                          {item.title}
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
                {chapter.lessons.length > 0 ? (
                  <ul className="mt-3 space-y-2 border-t border-slate-100 pt-3 text-sm text-slate-700">
                    {chapter.lessons.map((lesson) => (
                      <li key={lesson.node.id} data-testid={`mon-lesson-${lesson.node.id}`}>
                        {lesson.contents.length > 0 ? (
                          <Link
                            href={lessonHref(lesson.contents[0]!.slug)}
                            className="font-semibold text-slate-900 hover:text-blue-700 hover:underline"
                          >
                            {lesson.node.title}
                          </Link>
                        ) : (
                          <span className="text-slate-500">
                            {lesson.node.title}{" "}
                            <span className="text-[11px] italic text-slate-400">(chưa có nội dung)</span>
                          </span>
                        )}
                        {lesson.contents.length > 1 && (
                          <ul className="mt-1 space-y-0.5 pl-4 text-xs">
                            {lesson.contents.map((item) => (
                              <li key={item.id}>
                                <Link href={lessonHref(item.slug)} className="text-blue-700 hover:underline">
                                  {item.title}
                                </Link>
                              </li>
                            ))}
                          </ul>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : (
                  chapter.contents.length === 0 && (
                    <p className="mt-2 text-xs text-slate-500">Đang cập nhật các bài học của chương này.</p>
                  )
                )}
              </article>
            ))}
          </div>
        </section>

        <section className="rounded-3xl border border-blue-200 bg-gradient-to-br from-blue-50 via-white to-indigo-50 p-6 shadow-xs">
          <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
            <div>
              <h2 className="text-lg font-extrabold text-slate-900">Luyện câu hỏi {labels.short} theo cấu trúc THPTQG 2025+</h2>
              <p className="mt-1 text-xs text-slate-600">Mỗi câu có đề đầy đủ, đáp án và hướng dẫn giải.</p>
            </div>
            <Link
              href="/cau-hoi"
              className="inline-flex items-center rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-800"
            >
              Luyện câu hỏi công khai
            </Link>
          </div>
        </section>
      </main>
    </div>
  );
}
