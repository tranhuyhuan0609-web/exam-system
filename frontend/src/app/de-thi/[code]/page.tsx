import type { Metadata } from "next";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import React, { cache } from "react";
import { EnterExamByCodeShell } from "@/components/exam-room/EnterExamByCodeShell";
import { PublicSiteHeader } from "@/components/public/PublicSiteHeader";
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
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />
      <PublicSiteHeader active="de-thi" />
      <main data-testid="de-thi-paper-main" className="mx-auto max-w-4xl space-y-6 px-4 py-8">
        <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
          <Link href="/" className="hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <Link href="/de-thi" className="hover:underline">
            Đề thi thử
          </Link>
          <span>/</span>
          <span className="font-semibold text-slate-800">{p.title}</span>
        </nav>

        <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <h1 className="text-2xl font-extrabold tracking-tight sm:text-3xl">{p.title}</h1>
          <dl className="mt-4 grid grid-cols-3 gap-3 text-center" data-testid="de-thi-specs">
            <div className="rounded-xl bg-slate-50 p-3">
              <dt className="text-[11px] font-bold uppercase text-slate-500">Số câu</dt>
              <dd className="text-lg font-extrabold">{p.question_count}</dd>
            </div>
            <div className="rounded-xl bg-slate-50 p-3">
              <dt className="text-[11px] font-bold uppercase text-slate-500">Thời gian</dt>
              <dd className="text-lg font-extrabold">{durationLabel(p.duration_seconds)}</dd>
            </div>
            <div className="rounded-xl bg-slate-50 p-3">
              <dt className="text-[11px] font-bold uppercase text-slate-500">Thang điểm</dt>
              <dd className="text-lg font-extrabold">{Number(p.total_points)}</dd>
            </div>
          </dl>
          <Link
            href={`${paperHref(p.slug)}?lam-bai=1`}
            rel="nofollow"
            data-testid="de-thi-start"
            className="mt-5 inline-flex items-center rounded-xl bg-blue-700 px-5 py-3 text-sm font-bold text-white hover:bg-blue-800"
          >
            Làm bài thi thử ngay
          </Link>
          <p className="mt-2 text-xs text-slate-500">Bấm giờ, tự chấm khi nộp bài. Cần đăng nhập để lưu kết quả.</p>
        </section>

        <section aria-label="Ma trận đề" className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="text-base font-extrabold">Cấu trúc đề</h2>
          <table className="mt-3 w-full text-left text-sm" data-testid="de-thi-matrix">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-1">Phần</th>
                <th className="py-1">Dạng câu</th>
                <th className="py-1 text-right">Số câu</th>
                <th className="py-1 text-right">Điểm</th>
              </tr>
            </thead>
            <tbody>
              {paper.sections.map((s, idx) => (
                <tr key={s.section_code} className="border-t border-slate-100">
                  <td className="py-1.5">Phần {idx + 1}</td>
                  <td className="py-1.5">{ITEM_TYPE_LABELS[s.item_type] ?? s.item_type}</td>
                  <td className="py-1.5 text-right">{s.question_count}</td>
                  <td className="py-1.5 text-right">{Number(s.points)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section aria-label="Danh sách câu hỏi" className="space-y-3">
          <h2 className="text-base font-extrabold">Đề bài</h2>
          <ol className="space-y-3">
            {paper.items.map((item) => (
              <li
                key={item.sequence_order}
                data-testid={`de-thi-item-${item.sequence_order}`}
                className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
              >
                <p className="text-xs font-bold text-slate-500">Câu {item.sequence_order}</p>
                <div className="mt-1 text-sm">
                  <QuestionContent text={item.stem.text ?? ""} kind="stem" />
                </div>
                {item.options.length > 0 && (
                  <ul className="mt-2 grid gap-2 sm:grid-cols-2">
                    {item.options.map((o, idx) => (
                      <li key={`${item.sequence_order}-${o.key ?? idx}`} className="flex gap-2 rounded-xl bg-slate-50 px-3 py-2 text-sm">
                        <span className="font-bold text-indigo-800">{o.key ?? String.fromCharCode(65 + idx)}.</span>
                        <QuestionContent text={o.text ?? ""} kind="option" />
                      </li>
                    ))}
                  </ul>
                )}
                <Link
                  href={questionHref(item.question_id, item.stem.text)}
                  className="mt-2 inline-block text-xs font-bold text-blue-700 hover:underline"
                >
                  Xem đáp án và lời giải câu này →
                </Link>
              </li>
            ))}
          </ol>
        </section>
      </main>
    </div>
  );
}
