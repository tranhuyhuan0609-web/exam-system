import { Clock, FileText, GraduationCap } from "lucide-react";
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
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />
      <PublicSiteHeader active="de-thi" />
      <main data-testid="de-thi-library-main" className="mx-auto max-w-5xl space-y-6 px-4 py-8">
        <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
          <Link href="/" className="hover:text-blue-600 hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <span className="font-semibold text-slate-800 dark:text-slate-200">Đề thi thử</span>
        </nav>

        <section className="bento-card rounded-3xl p-6 sm:p-8">
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
            <div className="max-w-2xl space-y-2">
              <p className="inline-flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-wider text-blue-600 dark:text-blue-400">
                <FileText className="h-3.5 w-3.5" />
                <span>Chuẩn ma trận Bộ GD&amp;ĐT · Bấm giờ thi thật</span>
              </p>
              <h1 className="text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
                Thư viện đề thi thử miễn phí
              </h1>
              <p className="text-sm leading-relaxed text-slate-600 dark:text-slate-300">
                Đề trắc nghiệm theo từng môn và khối lớp, ghép từ ngân hàng câu hỏi đã kiểm duyệt. Có mã đề của giáo viên?{" "}
                Nhập ở đường dẫn giáo viên gửi (dạng <code className="rounded bg-slate-100 px-1 dark:bg-slate-800">/de-thi/MÃ-ĐỀ</code>).
              </p>
            </div>
            <Link
              href="/dgnl"
              className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs font-bold text-indigo-800 transition hover:bg-indigo-100 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200"
            >
              <GraduationCap className="h-4 w-4" />
              <span>Xem khung ĐGNL HSA · V-ACT · TSA →</span>
            </Link>
          </div>
        </section>

        {papers.length === 0 ? (
          <p data-testid="de-thi-library-empty" className="bento-card rounded-2xl p-6 text-sm text-slate-600 dark:text-slate-300">
            Chưa có đề thi thử công khai.
          </p>
        ) : (
          [...bySubject.entries()].map(([subject, list]) => (
            <section key={subject} aria-label={SUBJECT_NAMES[subject] ?? subject} className="space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-lg font-extrabold text-slate-900 dark:text-white">{SUBJECT_NAMES[subject] ?? subject}</h2>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-bold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                  {list.length} đề công khai
                </span>
              </div>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {list.map((paper) => (
                  <article
                    key={paper.id}
                    data-testid={`de-thi-card-${paper.slug}`}
                    className="bento-card flex flex-col justify-between rounded-2xl p-4 transition hover:border-blue-400 hover:shadow-sm"
                  >
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-bold">
                        <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-300">
                          {SUBJECT_NAMES[subject] ?? subject}
                        </span>
                        <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-blue-800 dark:bg-blue-950/60 dark:text-blue-300">
                          Lớp {gradeOf(paper)}
                        </span>
                      </div>
                      <h3 className="mt-2.5 text-sm font-extrabold leading-snug text-slate-900 dark:text-white">
                        <Link href={paperHref(paper.slug)} className="hover:text-blue-600 hover:underline">
                          {paper.title}
                        </Link>
                      </h3>
                    </div>
                    <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs dark:border-slate-800">
                      <p className="inline-flex items-center gap-1 font-medium text-slate-500 dark:text-slate-400">
                        <Clock className="h-3.5 w-3.5 text-blue-600" />
                        <span>
                          {paper.question_count} câu · {durationLabel(paper.duration_seconds)}
                        </span>
                      </p>
                      <Link href={paperHref(paper.slug)} className="font-bold text-blue-600 hover:underline dark:text-blue-400">
                        Xem đề →
                      </Link>
                    </div>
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
