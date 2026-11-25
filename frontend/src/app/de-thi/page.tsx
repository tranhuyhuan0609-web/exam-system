import type { Metadata } from "next";
import Link from "next/link";
import React from "react";
import { PublicSiteHeader } from "@/components/public/PublicSiteHeader";
import { paperHref } from "@/lib/public-seo-links";
import {
  breadcrumbJsonLd,
  durationLabel,
  fetchPublicPapers,
  jsonLdScript,
  PublicBackendUnavailableError,
  type PublicPaperEntry,
  resolveSiteUrl,
} from "@/lib/public-seo";

const SUBJECT_NAMES: Readonly<Record<string, string>> = {
  MATH: "Toán",
  PHYSICS: "Vật lí",
  CHEMISTRY: "Hóa học",
  BIOLOGY: "Sinh học",
};

export const metadata: Metadata = {
  title: "Thư viện đề thi thử miễn phí theo SGK | H2Edu",
  description: "Đề trắc nghiệm luyện tập miễn phí theo từng môn và khối lớp, làm bài bấm giờ và xem lời giải trên H2Edu.",
  alternates: { canonical: "/de-thi" },
  openGraph: { title: "Thư viện đề thi thử | H2Edu", type: "website", locale: "vi_VN", siteName: "H2Edu" },
};

function gradeOf(paper: PublicPaperEntry): string {
  return paper.grade_band.replace(/^GRADE_/, "");
}

/** The library of public practice papers, grouped by subject (a class's own exam is entered by its code at
 * /de-thi/<code>, which is not listed anywhere). */
export default async function PublicPaperLibraryPage() {
  const read = await fetchPublicPapers();
  if (read.status !== "ok") throw new PublicBackendUnavailableError("/de-thi");
  const papers = read.data;
  const bySubject = new Map<string, PublicPaperEntry[]>();
  for (const paper of papers) {
    const list = bySubject.get(paper.subject_code) ?? [];
    list.push(paper);
    bySubject.set(paper.subject_code, list);
  }
  for (const list of bySubject.values()) {
    list.sort((a, b) => gradeOf(a).localeCompare(gradeOf(b), "vi", { numeric: true }) || a.title.localeCompare(b.title, "vi"));
  }
  const siteUrl = resolveSiteUrl();
  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "CollectionPage",
        name: "Thư viện đề thi thử | H2Edu",
        url: `${siteUrl}/de-thi`,
        inLanguage: "vi",
        mainEntity: {
          "@type": "ItemList",
          numberOfItems: papers.length,
          itemListElement: papers.slice(0, 100).map((p, idx) => ({
            "@type": "ListItem",
            position: idx + 1,
            name: p.title,
            url: `${siteUrl}${paperHref(p.slug)}`,
          })),
        },
      },
      breadcrumbJsonLd(siteUrl, [
        { name: "Trang chủ", path: "/" },
        { name: "Đề thi thử", path: "/de-thi" },
      ]),
    ],
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />
      <PublicSiteHeader active="de-thi" />
      <main data-testid="de-thi-library-main" className="mx-auto max-w-5xl space-y-6 px-4 py-8">
        <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <h1 className="text-2xl font-extrabold tracking-tight sm:text-3xl">Thư viện đề thi thử miễn phí</h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-600">
            Đề trắc nghiệm theo từng môn và khối lớp, ghép từ ngân hàng câu hỏi đã kiểm duyệt. Có mã đề của giáo viên?{" "}
            Nhập ở đường dẫn giáo viên gửi (dạng <code className="rounded bg-slate-100 px-1">/de-thi/MÃ-ĐỀ</code>).
          </p>
        </section>
        {papers.length === 0 ? (
          <p data-testid="de-thi-library-empty" className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
            Chưa có đề thi thử công khai.
          </p>
        ) : (
          [...bySubject.entries()].map(([subject, list]) => (
            <section key={subject} aria-label={SUBJECT_NAMES[subject] ?? subject} className="space-y-3">
              <h2 className="text-lg font-extrabold">{SUBJECT_NAMES[subject] ?? subject}</h2>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {list.map((paper) => (
                  <article
                    key={paper.id}
                    data-testid={`de-thi-card-${paper.slug}`}
                    className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-xs hover:border-blue-300"
                  >
                    <h3 className="text-sm font-extrabold">
                      <Link href={paperHref(paper.slug)} className="hover:text-blue-700 hover:underline">
                        {paper.title}
                      </Link>
                    </h3>
                    <p className="mt-2 text-xs text-slate-600">
                      {paper.question_count} câu · {durationLabel(paper.duration_seconds)} · Lớp {gradeOf(paper)}
                    </p>
                  </article>
                ))}
              </div>
            </section>
          ))
        )}
      </main>
    </div>
  );
}
