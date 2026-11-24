import type { Metadata } from "next";
import Link from "next/link";
import React from "react";
import { DragDropQuestionWidget, resolveDragDropSpec } from "@/components/workspace/DragDropQuestionWidget";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { getBackendBaseUrl } from "@/lib/backend-proxy";

export interface PublicQuestionPageProps {
  params: Promise<{ id: string }>;
}

interface QuestionOption {
  readonly key?: string;
  readonly text?: string;
}

interface PublicQuestionRecord {
  readonly id: string;
  readonly stable_code: string;
  readonly item_type: string;
  readonly difficulty_level: string;
  readonly exam_framework_tags: readonly string[];
  readonly publication_status?: string;
  readonly visibility_scope?: string;
  readonly created_at?: string;
}

interface PublicQuestionStimulus {
  readonly id?: string;
  readonly stimulus_type?: string;
  readonly body?:
    | string
    | {
        readonly text?: string;
        readonly content?: string;
        readonly markdown?: string;
        readonly media?: unknown;
      }
    | null;
}

interface PublicQuestionDetailPayload {
  readonly question: PublicQuestionRecord;
  readonly shown_version: {
    readonly id: string;
    readonly version_no: number;
    readonly stem?: { readonly text?: string; readonly media?: unknown; readonly drag_drop?: unknown };
    readonly options?: readonly QuestionOption[];
    readonly created_at?: string;
  } | null;
  readonly stimulus?: PublicQuestionStimulus | null;
  readonly topic_slug?: string | null;
  readonly topic_name?: string | null;
}

function extractStimulusContent(stimulus: PublicQuestionStimulus | null | undefined): {
  readonly text: string;
  readonly media: unknown;
} {
  if (!stimulus?.body) return { text: "", media: undefined };
  if (typeof stimulus.body === "string") {
    return { text: stimulus.body.trim(), media: undefined };
  }
  const text =
    (typeof stimulus.body.text === "string" && stimulus.body.text) ||
    (typeof stimulus.body.content === "string" && stimulus.body.content) ||
    (typeof stimulus.body.markdown === "string" && stimulus.body.markdown) ||
    "";
  return { text: text.trim(), media: stimulus.body.media };
}

function buildPublicQuestionAssetUrl(questionId: string, assetId: string): string {
  return `/api/v1/questions/published/${encodeURIComponent(questionId)}/assets/${encodeURIComponent(assetId)}`;
}

function extractMediaFigures(
  media: unknown,
): readonly { readonly assetId: string; readonly alt: string }[] {
  if (!media) return [];
  const rawList = Array.isArray(media)
    ? media
    : typeof media === "object" && Array.isArray((media as Record<string, unknown>).media)
      ? ((media as Record<string, unknown>).media as unknown[])
      : [];

  const figures: { readonly assetId: string; readonly alt: string }[] = [];
  for (const entry of rawList) {
    if (!entry || typeof entry !== "object") continue;
    const item = entry as Record<string, unknown>;
    const rawId =
      typeof item.assetId === "string" && item.assetId
        ? item.assetId
        : item.type === "image" && typeof item.asset_id === "string" && item.asset_id
          ? item.asset_id
          : null;
    if (!rawId) continue;
    const alt =
      typeof item.alt === "string" && item.alt ? item.alt : `Hình ${figures.length + 1}`;
    figures.push({ assetId: rawId, alt });
  }
  return figures;
}

const ITEM_TYPE_LABELS: Readonly<Record<string, string>> = {
  SINGLE_CHOICE: "Trắc nghiệm (Phần I)",
  MULTIPLE_SELECT: "Nhiều lựa chọn",
  CLUSTER_TRUE_FALSE: "Đúng / Sai 4 ý (Phần II)",
  SHORT_NUMERIC: "Trả lời ngắn (Phần III)",
  ESSAY: "Tự luận",
  GROUP_STEM: "Câu hỏi chùm",
};

const DIFFICULTY_LABELS: Readonly<Record<string, string>> = {
  NB: "Nhận biết",
  TH: "Thông hiểu",
  VD: "Vận dụng",
  VDC: "Vận dụng cao",
};

const DEMO_QUESTION_BAYES: PublicQuestionDetailPayload = {
  question: {
    id: "demo-q-bayes-1",
    stable_code: "DEMO_C01_MCQ_001",
    item_type: "SINGLE_CHOICE",
    difficulty_level: "TH",
    exam_framework_tags: ["THPTQG_2025", "SGK_KNTT", "CONG_THUC_BAYES"],
    publication_status: "PUBLISHED",
    visibility_scope: "SYSTEM_PUBLIC",
    created_at: "2026-11-15T00:00:00Z",
  },
  shown_version: {
    id: "demo-v-1",
    version_no: 1,
    stem: {
      text: "Cho hai biến cố $A, B$ thỏa mãn $P(A)=0{,}4$, $P(B \\mid A)=0{,}7$ và $P(B \\mid \\overline{A})=0{,}2$. Tính xác suất có điều kiện $P(A \\mid B)$.",
    },
    options: [
      { key: "A", text: "$\\frac{7}{10}$" },
      { key: "B", text: "$\\frac{1}{2}$" },
      { key: "C", text: "$\\frac{3}{5}$" },
      { key: "D", text: "$\\frac{2}{5}$" },
    ],
    created_at: "2026-11-15T00:00:00Z",
  },
  topic_slug: "cong-thuc-bayes",
  topic_name: "Công thức xác suất toàn phần và Công thức Bayes (Toán 12 - KNTT)",
};

function resolveSiteUrl(): string {
  return (process.env.NEXT_PUBLIC_SITE_URL || process.env.SITE_URL || "https://h2edu.vn").replace(
    /\/+$/,
    "",
  );
}

function inferTopicSlug(payload: PublicQuestionDetailPayload): string {
  if (typeof payload.topic_slug === "string" && payload.topic_slug.trim()) {
    return payload.topic_slug.trim();
  }
  const stem = payload.shown_version?.stem?.text?.toLowerCase() ?? "";
  const tags = (
    Array.isArray(payload.question.exam_framework_tags) ? payload.question.exam_framework_tags : []
  )
    .join(" ")
    .toLowerCase();
  if (stem.includes("bayes") || tags.includes("bayes")) {
    return "cong-thuc-bayes";
  }
  return "cong-thuc-bayes";
}

function toPlainSnippet(raw: string, maxLen = 160): string {
  const cleaned = raw
    .replace(/\\href\{[^}]*\}\{([^}]*)\}/gi, "$1")
    .replace(/javascript\s*:|data\s*:/gi, "")
    .replace(/[#*`>_]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned) return "Câu hỏi luyện thi chuẩn THPTQG 2025 trên hệ thống học liệu H2Edu.";
  return cleaned.length > maxLen ? `${cleaned.slice(0, maxLen - 3)}...` : cleaned;
}

async function fetchPublicQuestionServer(
  id: string,
): Promise<PublicQuestionDetailPayload | null> {
  const endpoint = `${getBackendBaseUrl()}/api/v1/questions/published/${encodeURIComponent(id)}`;
  try {
    const res = await fetch(endpoint, {
      next: { revalidate: 300 },
      headers: { Accept: "application/json" },
      ...(typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
        ? { signal: AbortSignal.timeout(2500) }
        : {}),
    });
    if (res.ok) {
      const data = (await res.json()) as PublicQuestionDetailPayload;
      if (data?.question?.id && data?.shown_version) {
        return data;
      }
    }
  } catch {
    // Fallback cleanly when backend is unreachable or offline
  }

  if (id === "demo-q-bayes-1") {
    return DEMO_QUESTION_BAYES;
  }
  return null;
}

export async function generateMetadata({
  params,
}: PublicQuestionPageProps): Promise<Metadata> {
  const { id } = await params;
  const payload = await fetchPublicQuestionServer(id);

  if (!payload || !payload.shown_version) {
    return {
      title: "Không tìm thấy câu hỏi | H2Edu",
      description: "Câu hỏi này chưa được xuất bản công khai hoặc không còn tồn tại trên H2Edu.",
      robots: { index: false, follow: true },
    };
  }

  const stemText = payload.shown_version.stem?.text ?? "";
  const snippet = toPlainSnippet(stemText, 110);
  const title = `Câu hỏi ${payload.question.stable_code}: ${snippet} | H2Edu`;
  const description = toPlainSnippet(stemText, 165);

  return {
    title,
    description,
    alternates: {
      canonical: `/cau-hoi/${encodeURIComponent(payload.question.id)}`,
    },
    openGraph: {
      title,
      description,
      type: "article",
      locale: "vi_VN",
      siteName: "H2Edu",
    },
  };
}

export default async function PublicQuestionPage({ params }: PublicQuestionPageProps) {
  const { id } = await params;
  const payload = await fetchPublicQuestionServer(id);

  if (!payload || !payload.shown_version) {
    return (
      <div className="min-h-screen bg-slate-50 text-slate-900">
        <header className="border-b border-slate-200 bg-white">
          <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3">
            <Link href="/" className="text-base font-extrabold tracking-tight text-slate-900">
              H2Edu
            </Link>
            <Link href="/hoc-lieu/cong-thuc-bayes" className="text-xs font-bold text-blue-700 hover:underline">
              Kho học liệu 4 cấp →
            </Link>
          </div>
        </header>

        <main className="mx-auto max-w-3xl px-4 py-12">
          <section
            data-testid="cau-hoi-not-found"
            className="rounded-3xl border border-slate-200 bg-white p-8 text-center shadow-xs"
          >
            <p className="inline-flex rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-900">
              404 · Không tìm thấy câu hỏi công khai
            </p>
            <h1 className="mt-4 text-2xl font-extrabold text-slate-900">
              Không tìm thấy câu hỏi #{id}
            </h1>
            <p className="mx-auto mt-2 max-w-lg text-sm text-slate-600">
              Câu hỏi này có thể thuộc kho riêng tư của giáo viên, chưa vượt qua quy trình thẩm định xuất bản, hoặc đường dẫn không tồn tại.
            </p>
            <div className="mt-6 flex flex-wrap justify-center gap-3">
              <Link
                href="/hoc-lieu/cong-thuc-bayes"
                data-testid="cau-hoi-fallback-study-link"
                className="rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white shadow-xs hover:bg-blue-800"
              >
                Khám phá Học liệu THPTQG
              </Link>
              <Link
                href="/phong-thi/demo-attempt?demo=1"
                className="rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-bold text-slate-800 hover:bg-slate-50"
              >
                Vào phòng thi thử miễn phí
              </Link>
            </div>
          </section>
        </main>
      </div>
    );
  }

  const { question, shown_version: shownVersion } = payload;
  const stemText = shownVersion.stem?.text ?? "";
  const stemFigures = extractMediaFigures(shownVersion.stem?.media);
  const stimulusContent = extractStimulusContent(payload.stimulus);
  const stimulusFigures = extractMediaFigures(stimulusContent.media);
  const hasStimulus = stimulusContent.text.length > 0 || stimulusFigures.length > 0;
  const options = shownVersion.options ?? [];
  const examFrameworkTags = Array.isArray(question.exam_framework_tags)
    ? question.exam_framework_tags
    : [];
  const topicSlug = inferTopicSlug(payload);
  const topicName = payload.topic_name || "Chuyên đề ôn thi THPTQG chuẩn SGK KNTT";
  const siteUrl = resolveSiteUrl();
  const canonicalUrl = `${siteUrl}/cau-hoi/${encodeURIComponent(question.id)}`;

  const qaJsonLd = {
    "@context": "https://schema.org",
    "@type": "QAPage",
    mainEntity: {
      "@type": "Question",
      name: `Câu hỏi ${question.stable_code} (${ITEM_TYPE_LABELS[question.item_type] ?? question.item_type})`,
      text: toPlainSnippet(stemText, 500),
      // Zero Answer Leak: answers are verified interactively in Study Hub / Exam Room
      answerCount: 0,
      dateCreated: shownVersion.created_at ?? question.created_at ?? "2026-11-15T00:00:00Z",
      keywords: examFrameworkTags.join(", "),
      url: canonicalUrl,
    },
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(qaJsonLd).replace(/</g, "\\u003c"),
        }}
      />

      <header className="border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <Link href="/" className="flex items-center gap-2">
            <span className="text-base font-extrabold tracking-tight text-slate-900">H2Edu</span>
            <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[11px] font-bold text-blue-700">
              Ngân hàng câu hỏi chuẩn hóa
            </span>
          </Link>
          <nav aria-label="Điều hướng câu hỏi" className="flex items-center gap-4 text-xs font-semibold text-slate-700">
            <Link href="/cau-hoi" className="hover:text-blue-700">
              Ngân hàng câu hỏi
            </Link>
            <Link href="/hoc-lieu" className="hover:text-blue-700">
              Kho học liệu
            </Link>
            <Link href={`/hoc-lieu/${encodeURIComponent(topicSlug)}`} className="hover:text-blue-700">
              Lý thuyết chuyên đề
            </Link>
            <Link href="/phong-thi/demo-attempt?demo=1" className="hover:text-blue-700">
              Phòng thi thử
            </Link>
          </nav>
        </div>
      </header>

      <main data-testid="cau-hoi-seo-main" className="mx-auto max-w-4xl space-y-6 px-4 py-8">
        <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
          <Link href="/" className="hover:text-blue-700 hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <Link href="/cau-hoi" className="hover:text-blue-700 hover:underline">
            Ngân hàng câu hỏi
          </Link>
          <span>/</span>
          <Link
            href={`/hoc-lieu/${encodeURIComponent(topicSlug)}`}
            className="hover:text-blue-700 hover:underline"
          >
            {topicName}
          </Link>
          <span>/</span>
          <span className="font-mono font-semibold text-slate-800">{question.stable_code}</span>
        </nav>

        <article className="space-y-5 rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-bold text-indigo-900">
                  {question.exam_framework_tags.includes("DRAG_DROP")
                    ? "Kéo thả (Điền từ / Nối bảng)"
                    : ITEM_TYPE_LABELS[question.item_type] ?? question.item_type}
                </span>
                {question.item_type === "SHORT_NUMERIC" && question.exam_framework_tags.includes("ALSO_ESSAY") && (
                  <span className="rounded-full bg-violet-100 px-2.5 py-0.5 text-xs font-bold text-violet-900">
                    + Tự luận
                  </span>
                )}
                <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-bold text-blue-800">
                  Mức độ: {DIFFICULTY_LABELS[question.difficulty_level] ?? question.difficulty_level}
                </span>
              </div>
              <h1 className="pt-1 text-xl font-extrabold tracking-tight text-slate-900 sm:text-2xl">
                Câu hỏi {question.stable_code} — {topicName}
              </h1>
            </div>

            {examFrameworkTags.length > 0 && (
              <div className="flex flex-wrap gap-1.5" aria-label="Thẻ chuyên đề">
                {examFrameworkTags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-semibold text-slate-700"
                  >
                    #{tag}
                  </span>
                ))}
              </div>
            )}
          </div>

          {hasStimulus && (
            <section
              data-testid="cau-hoi-stimulus"
              aria-label="Đề dẫn chung"
              className="rounded-2xl border border-indigo-100 bg-indigo-50/40 p-4 text-sm leading-relaxed text-slate-800"
            >
              <p className="mb-2 text-[11px] font-extrabold uppercase tracking-wider text-indigo-800">
                Đề dẫn chung
              </p>
              {stimulusContent.text && <QuestionContent text={stimulusContent.text} kind="stem" />}
              {stimulusFigures.length > 0 && (
                <div className="mt-3 flex flex-col gap-3">
                  {stimulusFigures.map((fig) => (
                    <figure
                      key={`stimulus-fig-${fig.assetId}`}
                      className="overflow-hidden rounded-xl border border-slate-200 bg-white p-2"
                    >
                      <img
                        data-testid={`cau-hoi-public-figure-${fig.assetId}`}
                        src={buildPublicQuestionAssetUrl(question.id, fig.assetId)}
                        alt={fig.alt}
                        loading="lazy"
                        className="mx-auto max-h-96 max-w-full object-contain"
                      />
                    </figure>
                  ))}
                </div>
              )}
            </section>
          )}

          <section aria-label="Nội dung câu hỏi" className="text-base leading-relaxed text-slate-900">
            <QuestionContent text={stemText} kind="stem" />
            {(() => {
              const dd = resolveDragDropSpec(payload.shown_version?.stem);
              return dd ? <DragDropQuestionWidget spec={dd} questionKey={question.id} /> : null;
            })()}
            {stemFigures.length > 0 && (
              <div className="mt-4 flex flex-col gap-3">
                {stemFigures.map((fig) => (
                  <figure
                    key={`stem-fig-${fig.assetId}`}
                    className="overflow-hidden rounded-2xl border border-slate-200 bg-slate-50/50 p-3"
                  >
                    <img
                      data-testid={`cau-hoi-public-figure-${fig.assetId}`}
                      src={buildPublicQuestionAssetUrl(question.id, fig.assetId)}
                      alt={fig.alt}
                      loading="lazy"
                      className="mx-auto max-h-96 max-w-full object-contain"
                    />
                    <figcaption className="mt-2 text-center text-xs text-slate-500">
                      {fig.alt}
                    </figcaption>
                  </figure>
                ))}
              </div>
            )}
          </section>

          {options.length > 0 && (
            <section aria-label="Các phương án lựa chọn">
              <ul className="grid gap-3 sm:grid-cols-2">
                {options.map((opt, idx) => {
                  const label = opt.key ?? String.fromCharCode(65 + idx);
                  return (
                    <li
                      key={`${question.id}-opt-${label}-${idx}`}
                      data-testid={`cau-hoi-option-${label}`}
                      className="flex items-start gap-2.5 rounded-2xl border border-slate-200 bg-slate-50/70 px-4 py-3 text-sm text-slate-800"
                    >
                      <span className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-white font-bold text-indigo-800 ring-1 ring-slate-300">
                        {label}
                      </span>
                      <div className="min-w-0 flex-1 pt-0.5">
                        <QuestionContent text={opt.text ?? ""} kind="option" />
                      </div>
                    </li>
                  );
                })}
              </ul>
            </section>
          )}
        </article>

        {/* Conversion CTA funnel into H2Edu Study Hub & Exam Room */}
        <section
          aria-label="Luyện tập tương tác trên H2Edu"
          className="rounded-3xl border border-blue-200 bg-gradient-to-br from-blue-50 via-white to-indigo-50 p-6 shadow-xs sm:p-7"
        >
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-center">
            <div className="max-w-xl">
              <p className="text-xs font-extrabold uppercase tracking-wider text-blue-700">
                Giải thích từng bước &amp; Luyện tập tương tác
              </p>
              <h2 className="mt-1 text-lg font-extrabold text-slate-900">
                Muốn kiểm tra đáp án chi tiết và luyện thêm biến thể cùng chuyên đề?
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                Mở học liệu 4 cấp để xem lý thuyết đóng khung, phương pháp giải 4 bước, hỏi Gia sư AI không lộ đáp số và lưu câu sai vào sổ tay ôn tập.
              </p>
            </div>
            <div className="flex flex-wrap gap-2.5">
              <Link
                href={`/hoc-lieu/${encodeURIComponent(topicSlug)}`}
                data-testid="cau-hoi-cta-hoc-lieu"
                className="inline-flex items-center rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white shadow-xs transition hover:bg-blue-800"
              >
                Làm ngay đề luyện tập cùng chuyên đề này
              </Link>
              <Link
                href="/phong-thi/demo-attempt?demo=1"
                data-testid="cau-hoi-cta-exam"
                className="inline-flex items-center rounded-xl border border-indigo-200 bg-white px-4 py-2.5 text-sm font-bold text-indigo-800 transition hover:bg-indigo-50"
              >
                Vào phòng thi thử THPTQG
              </Link>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
