import type { Metadata } from "next";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import React, { cache } from "react";
import { EnterExamByCodeShell } from "@/components/exam-room/EnterExamByCodeShell";
import { PaperDownloadButtons } from "@/components/public/PaperDownloadButtons";
import { PublicSiteHeader } from "@/components/public/PublicSiteHeader";
import { SiteFooter } from "@/components/site/SiteFooter";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { isPublicPaperSlug, paperHref, questionHref } from "@/lib/public-seo-links";
import {
  breadcrumbJsonLd,
  durationLabel,
  fetchPublicPaper,
  jsonLdScript,
  PublicBackendUnavailableError,
  type PublicPaperDetail,
  resolveSiteUrl,
  toPlainSnippet,
} from "@/lib/public-seo";

export interface ExamShareCodePageProps {
  params: Promise<{ code: string }>;
  searchParams?: Promise<{ "lam-bai"?: string }>;
}

const ITEM_TYPE_LABELS: Readonly<Record<string, string>> = {
  SINGLE_CHOICE: "Trắc nghiệm nhiều phương án",
  CLUSTER_TRUE_FALSE: "Đúng / Sai",
  SHORT_NUMERIC: "Trả lời ngắn",
  ESSAY: "Tự luận",
};

/** The asset ids of a stem's pictures (`stem.media`: `{type: "image", asset_id}`). */
function stemFigures(media: unknown): string[] {
  if (!Array.isArray(media)) return [];
  return media
    .map((m) => (m && typeof m === "object" ? String((m as Record<string, unknown>).asset_id ?? "") : ""))
    .filter((id) => /^[0-9a-f-]{36}$/i.test(id));
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** `/de-thi/<x>` is two things: a public practice paper when `<x>` is its slug (or id: redirected to the slug), and
 * otherwise the entry of a class exam by the code (or the id) a teacher shared (never indexed). An id that is not a
 * public paper is a class exam's link, not a 404. */
const loadPaper = cache(async (code: string): Promise<PublicPaperDetail | null> => {
  const isId = UUID.test(code);
  if (!isId && !isPublicPaperSlug(code)) return null;
  const read = await fetchPublicPaper(code);
  if (read.status === "not_found") {
    if (isId) return null;
    notFound();
  }
  if (read.status === "error") throw new PublicBackendUnavailableError(`/de-thi/${code}`, read.httpStatus);
  return read.data;
});

export async function generateMetadata({ params }: ExamShareCodePageProps): Promise<Metadata> {
  const code = decodeURIComponent((await params).code);
  const paper = await loadPaper(code);
  if (!paper) {
    return { title: "Vào phòng thi bằng mã đề | H2Edu", robots: { index: false, follow: false } };
  }
  const p = paper.paper;
  const title = `${p.title} (${p.question_count} câu, ${durationLabel(p.duration_seconds)}) | H2Edu`;
  const description = toPlainSnippet(
    `${p.title}: ${p.question_count} câu, làm bài ${durationLabel(p.duration_seconds)}. ` +
      (paper.items[0]?.stem.text ?? ""),
    165,
  );
  return {
    title,
    description,
    alternates: { canonical: paperHref(p.slug) },
    openGraph: { title, description, type: "article", locale: "vi_VN", siteName: "H2Edu" },
  };
}

export default async function ExamShareCodePage({ params, searchParams }: ExamShareCodePageProps) {
  const code = decodeURIComponent((await params).code);
  const paper = await loadPaper(code);
  if (!paper) {
    return <EnterExamByCodeShell code={code} />;
  }
  const p = paper.paper;
  if ((await searchParams)?.["lam-bai"]) {
    // "Làm bài thi thử ngay": the exam room's own entry (sign-in, then an attempt of this published paper); sign-in
    // comes back here, not to the landing page
    return <EnterExamByCodeShell code={p.id} returnPath={`${paperHref(p.slug)}?lam-bai=1`} />;
  }
  if (code !== p.slug) permanentRedirect(paperHref(p.slug)); // reached by id: one URL per paper

  const siteUrl = resolveSiteUrl();
  const url = `${siteUrl}${paperHref(p.slug)}`;
  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Quiz",
        name: p.title,
        url,
        inLanguage: "vi",
        educationalLevel: p.grade_band.replace(/^GRADE_/, "Lớp "),
        timeRequired: `PT${Math.round(p.duration_seconds / 60)}M`,
        numberOfQuestions: p.question_count,
        isAccessibleForFree: true,
        provider: { "@type": "Organization", name: "H2Edu" },
        hasPart: paper.items.map((item) => ({
          "@type": "Question",
          name: toPlainSnippet(item.stem.text ?? "", 160, `Câu ${item.sequence_order}`),
          url: `${siteUrl}${questionHref(item.question_id, item.stem.text)}`,
        })),
      },
      breadcrumbJsonLd(siteUrl, [
        { name: "Trang chủ", path: "/" },
        { name: "Đề thi thử", path: "/de-thi" },
        { name: p.title, path: paperHref(p.slug) },
      ]),
    ],
  };
  return (
    <div className="min-h-screen bg-[var(--bg-canvas)]">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />
      <PublicSiteHeader active="de-thi" />
      <main data-testid="de-thi-paper-main" className="container-x py-6 sm:py-8">
        <nav aria-label="Breadcrumb" className="muted flex flex-wrap items-center gap-1.5 text-xs">
          <Link href="/" className="hover:text-blue-600 hover:underline">
            Trang chủ
          </Link>
          <span aria-hidden>›</span>
          <Link href="/de-thi" className="hover:text-blue-600 hover:underline">
            Đề thi thử
          </Link>
          <span aria-hidden>›</span>
          <span className="font-semibold text-slate-800 dark:text-slate-100">{p.title}</span>
        </nav>

        <div className="mt-4 grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
          <div className="min-w-0 space-y-5">
            <section className="card relative overflow-hidden p-6 sm:p-8">
              <div className="grid-dots pointer-events-none absolute inset-0 opacity-30" aria-hidden />
              <div className="relative">
                <p className="text-xs font-extrabold uppercase tracking-[0.14em] text-blue-600 dark:text-blue-400">
                  Đề thi thử TN THPT · Có đáp án và lời giải
                </p>
                <h1 className="h-page mt-2">{p.title}</h1>
                <dl className="mt-5 grid grid-cols-3 gap-3 text-center" data-testid="de-thi-specs">
                  {[
                    ["Số câu", String(p.question_count)],
                    ["Thời gian", durationLabel(p.duration_seconds)],
                    ["Thang điểm", String(Number(p.total_points))],
                  ].map(([label, value]) => (
                    <div key={label} className="rounded-2xl bg-blue-50 p-3 dark:bg-blue-500/10">
                      <dt className="muted text-[11px] font-bold uppercase">{label}</dt>
                      <dd className="text-lg font-extrabold text-blue-700 dark:text-blue-300">{value}</dd>
                    </div>
                  ))}
                </dl>
                <div className="mt-5 flex flex-wrap items-start gap-2">
                  <Link
                    href={`${paperHref(p.slug)}?lam-bai=1`}
                    rel="nofollow"
                    data-testid="de-thi-start"
                    className="btn btn-primary btn-lg"
                  >
                    Vào phòng thi
                  </Link>
                  <PaperDownloadButtons slug={p.slug} />
                </div>
                <p className="muted mt-3 text-xs">
                  Phòng thi bấm giờ, tự chấm khi nộp bài. Đăng nhập để lưu kết quả và tải file PDF có đáp án.
                </p>
              </div>
            </section>

            <section aria-label="Danh sách câu hỏi" className="space-y-3">
              <h2 className="text-lg font-extrabold">Đề bài</h2>
              <ol className="space-y-3">
                {paper.items.map((item) => (
                  <li
                    key={item.sequence_order}
                    data-testid={`de-thi-item-${item.sequence_order}`}
                    className="card p-4 sm:p-5"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-extrabold text-blue-700 dark:text-blue-300">
                        Câu {item.sequence_order}.
                      </span>
                      <span className="chip bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                        {ITEM_TYPE_LABELS[item.item_type] ?? item.item_type}
                      </span>
                    </div>
                    <div className="mt-2 text-[15px] leading-relaxed">
                      <QuestionContent text={item.stem.text ?? ""} kind="stem" />
                    </div>
                    {stemFigures(item.stem.media).length > 0 && (
                      <div className="mt-3 flex flex-wrap justify-center gap-3">
                        {stemFigures(item.stem.media).map((assetId, n) => (
                          // eslint-disable-next-line @next/next/no-img-element -- a figure served by the public question route
                          <img
                            key={assetId}
                            data-testid={`de-thi-figure-${assetId}`}
                            src={`/api/v1/questions/published/${encodeURIComponent(item.question_id)}/assets/${encodeURIComponent(assetId)}`}
                            alt={`Hình câu ${item.sequence_order}${n ? ` (${n + 1})` : ""}`}
                            loading="lazy"
                            className="max-h-72 max-w-full rounded-xl border border-slate-200 bg-white p-2 dark:border-slate-700"
                          />
                        ))}
                      </div>
                    )}
                    {item.options.length > 0 && (
                      <ul className="mt-3 grid gap-2 sm:grid-cols-2">
                        {item.options.map((o, idx) => (
                          <li key={`${item.sequence_order}-${o.key ?? idx}`} className="opt">
                            <span className="opt-letter">{o.key ?? String.fromCharCode(65 + idx)}</span>
                            <div className="min-w-0 flex-1 pt-0.5">
                              <QuestionContent text={o.text ?? ""} kind="option" />
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                    <div className="mt-3 flex justify-end">
                      <Link href={questionHref(item.question_id, item.stem.text)} className="btn btn-soft btn-sm">
                        Xem đáp án và lời giải câu này →
                      </Link>
                    </div>
                  </li>
                ))}
              </ol>
            </section>
          </div>

          <aside className="space-y-4 lg:sticky lg:top-32 lg:self-start" aria-label="Thông tin đề">
            <section aria-label="Ma trận đề" className="card p-5">
              <h2 className="text-base font-extrabold">Cấu trúc đề</h2>
              <table className="mt-3 w-full text-left text-sm" data-testid="de-thi-matrix">
                <thead className="muted text-xs">
                  <tr>
                    <th className="py-1">Phần</th>
                    <th className="py-1">Dạng câu</th>
                    <th className="py-1 text-right">Số câu</th>
                    <th className="py-1 text-right">Điểm</th>
                  </tr>
                </thead>
                <tbody>
                  {paper.sections.map((s, idx) => (
                    <tr key={s.section_code} className="border-t border-slate-100 dark:border-slate-800">
                      <td className="py-1.5">Phần {idx + 1}</td>
                      <td className="py-1.5">{ITEM_TYPE_LABELS[s.item_type] ?? s.item_type}</td>
                      <td className="py-1.5 text-right">{s.question_count}</td>
                      <td className="py-1.5 text-right">{Number(s.points)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
            <section className="card p-5">
              <h2 className="text-base font-extrabold">File PDF của đề</h2>
              <p className="muted mt-1 text-xs leading-relaxed">
                Hai file A4 có logo H2Edu: đề bài để in làm, và đáp án kèm lời giải chi tiết để tự chấm.
              </p>
              <div className="mt-3">
                <PaperDownloadButtons slug={p.slug} />
              </div>
            </section>
            <Link href="/de-thi" className="btn btn-ghost w-full">
              ← Các đề thi thử khác
            </Link>
          </aside>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
