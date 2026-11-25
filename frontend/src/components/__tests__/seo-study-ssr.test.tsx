// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import PublicQuestionDirectoryPage, {
  generateMetadata as generateQuestionDirectoryMetadata,
} from "@/app/cau-hoi/page";
import PublicQuestionPage, {
  generateMetadata as generateQuestionMetadata,
} from "@/app/cau-hoi/[id]/page";
import SubjectCurriculumSeoPage, {
  generateMetadata as generateSubjectCurriculumMetadata,
} from "@/app/hoc-lieu/mon/[code]/page";
import StudyLibraryDirectoryPage, {
  generateMetadata as generateStudyDirectoryMetadata,
} from "@/app/hoc-lieu/page";
import StudyDocumentPage, {
  generateMetadata as generateStudyMetadata,
} from "@/app/hoc-lieu/[slug]/page";
import robots from "@/app/robots";
import sitemap, { generateSitemaps } from "@/app/sitemap";
import { StudyHubShell } from "@/components/study-hub/StudyHubShell";
import { createDemoStudyDocument } from "@/components/study-hub/types";
import { buildSessionFromRawToken, clearAuthSession, setAuthSession } from "@/lib/auth-client";
import { questionHref } from "@/lib/public-seo-links";

function encodeFakeJwt(payload: Record<string, unknown>): string {
  const header = Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url");
  const body = Buffer.from(JSON.stringify(payload), "utf-8").toString("base64url");
  return `${header}.${body}.sig`;
}

afterEach(() => {
  cleanup();
  clearAuthSession();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("SSR & SEO Study Hub (/hoc-lieu/[slug])", () => {
  it("fetches backend content server-side with revalidate=300, renders 5 blocks + JSON-LD Article & BreadcrumbList, and escapes XSS", async () => {
    const fetchMock = vi.fn(async (_input?: RequestInfo | URL, _init?: RequestInit) => {
      return new Response(
        JSON.stringify({
          item: {
            id: "11111111-1111-4111-8111-111111111111",
            slug: "cong-thuc-bayes-live",
            content_type: "LESSON",
            access_tier: "FREE",
          },
          version: {
            title: "Công thức Bayes và xác suất toàn phần (SSR Live)",
            summary_md: "Tóm tắt chuẩn cho Googlebot và học sinh 12. </script> <img src=x>",
            blocks: [
              {
                block_order: 1,
                block_type: "THEORY_SUMMARY",
                payload_json: { title: "Khái niệm", content: "Xác suất hậu nghiệm $P(A \\mid B)$." },
              },
              {
                block_order: 2,
                block_type: "FORMULA_BOX",
                payload_json: {
                  title: "Công thức chuẩn",
                  latex: "$$P(A \\mid B) = \\frac{P(A)P(B \\mid A)}{P(B)}$$",
                },
              },
              {
                block_order: 3,
                block_type: "METHOD_STEPS",
                payload_json: {
                  title: "Các bước giải",
                  content: "4 bước chuẩn:",
                  steps: ["Bước 1: Gọi biến cố", "Bước 2: Áp dụng Bayes"],
                },
              },
              {
                block_order: 4,
                block_type: "TIP_WARNING",
                payload_json: {
                  title: "Cảnh báo bẫy",
                  content: "Tránh nhầm chiều điều kiện.",
                },
              },
              {
                block_order: 5,
                block_type: "WORKED_EXAMPLE",
                payload_json: {
                  title: "Ví dụ minh họa",
                  content: "Tính $P(A \\mid B)$ biết $P(A)=0.5$.",
                  solution_md: "Đáp án chuẩn $= 0.8$.",
                },
              },
            ],
          },
          has_pdf: true,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateStudyMetadata({
      params: Promise.resolve({ slug: "cong-thuc-bayes-live" }),
    });
    expect(meta.title).toContain("Công thức Bayes và xác suất toàn phần (SSR Live)");
    expect(meta.description).toContain("Tóm tắt chuẩn cho Googlebot");
    expect((meta.openGraph as { type?: string } | undefined)?.type).toBe("article");

    const element = await StudyDocumentPage({
      params: Promise.resolve({ slug: "cong-thuc-bayes-live" }),
      searchParams: Promise.resolve({}),
    });
    const { container } = render(element);

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/content/by-slug/cong-thuc-bayes-live"),
      expect.objectContaining({ next: { revalidate: 300 } }),
    );
    const firstStudyCallInit = fetchMock.mock.calls[0]?.[1] as RequestInit | undefined;
    const studyHeaders = (firstStudyCallInit?.headers ?? {}) as Record<string, string>;
    expect(studyHeaders.Authorization ?? studyHeaders.authorization).toBeUndefined();
    expect(screen.getByText("Công thức Bayes và xác suất toàn phần (SSR Live)")).toBeTruthy();
    expect(screen.getByTestId("study-ssr-summary").textContent).toContain("Tóm tắt chuẩn cho Googlebot");
    expect(screen.getByTestId("study-block-THEORY_SUMMARY")).toBeTruthy();
    expect(screen.getByTestId("study-block-FORMULA_BOX")).toBeTruthy();
    expect(screen.getByTestId("study-block-METHOD_STEPS")).toBeTruthy();
    expect(screen.getByTestId("study-block-TIP_WARNING")).toBeTruthy();
    expect(screen.getByTestId("study-block-WORKED_EXAMPLE")).toBeTruthy();

    const ldScript = container.querySelector('script[type="application/ld+json"]');
    expect(ldScript).toBeTruthy();
    expect(ldScript?.innerHTML).not.toContain("</script>");
    const ldJson = JSON.parse(ldScript!.textContent || "{}") as {
      "@graph": Array<{ "@type": string; headline?: string }>;
    };
    const types = ldJson["@graph"].map((g) => g["@type"]);
    expect(types).toContain("Article");
    expect(types).toContain("BreadcrumbList");
  });

  it("answers a real HTTP 404 (notFound) for an unknown lesson and a 5xx for an outage, never the Bayes demo", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ error_code: "NOT_FOUND" }), { status: 404 })));
    const props = { params: Promise.resolve({ slug: "khong-ton-tai" }), searchParams: Promise.resolve({}) };
    await expect(StudyDocumentPage(props)).rejects.toMatchObject({ digest: expect.stringContaining("404") });
    await expect(generateStudyMetadata({ params: Promise.resolve({ slug: "khong-ton-tai" }) })).rejects.toMatchObject({
      digest: expect.stringContaining("404"),
    });

    vi.stubGlobal("fetch", vi.fn(async () => {
      throw new Error("ECONNREFUSED");
    }));
    const outage = StudyDocumentPage({ params: Promise.resolve({ slug: "cong-thuc-bayes" }), searchParams: Promise.resolve({}) });
    await expect(outage).rejects.toThrow(/public backend unavailable/);
    await expect(outage).rejects.not.toMatchObject({ digest: expect.stringContaining("404") });
  });

  it("renders StudyHubShell immediately from initialDocument without loading skeleton while syncing logged-in user progress & error notes", async () => {
    const token = encodeFakeJwt({
      sub: "learner-ssr-1",
      tenant_id: "tenant-h2edu",
      roles: ["LEARNER"],
    });
    setAuthSession(buildSessionFromRawToken(token)!);

    const ssrDoc = createDemoStudyDocument("cong-thuc-bayes");
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/v1/error-notes") {
        return new Response(
          JSON.stringify([
            {
              id: "en-live-sync-1",
              question_version_id: "Q-SYNC-001",
              consecutive_correct_count: 1,
              status: "ACTIVE",
              wrong_count: 3,
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/v1/learners/me/dashboard") {
        return new Response(JSON.stringify({ active_streak: 7 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    });

    render(
      <StudyHubShell
        slug="cong-thuc-bayes"
        initialDocument={ssrDoc}
        initialSummaryMd="Tóm tắt từ SSR"
        fetchFn={fetchMock as unknown as typeof fetch}
      />,
    );

    // No loading skeleton flash — blocks visible on first render
    expect(screen.queryByTestId("workspace-loading-skeleton")).toBeNull();
    expect(screen.getByTestId("study-ssr-summary").textContent).toContain("Tóm tắt từ SSR");
    expect(screen.getByTestId("study-block-THEORY_SUMMARY")).toBeTruthy();

    await waitFor(() => {
      expect(screen.getByTestId("study-learner-progress-pill").textContent).toContain("Chuỗi học tập: 7 ngày");
      expect(screen.getByTestId("drawer-error-note-en-live-sync-1")).toBeTruthy();
    });
    // Did not wastefully re-fetch /content/by-slug when initialDocument was already supplied by SSR
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes("/api/v1/content/by-slug")),
    ).toBe(false);
  });
});

/** A fetch that answers by URL (first matching fragment wins); anything else is a 404. */
function routedFetch(routes: ReadonlyArray<readonly [string, unknown]>) {
  return vi.fn(async (input?: RequestInfo | URL, _init?: RequestInit) => {
    const url = String(input);
    const hit = routes.find(([fragment]) => url.includes(fragment));
    if (!hit) return new Response(JSON.stringify({ error_code: "NOT_FOUND" }), { status: 404 });
    return new Response(JSON.stringify(hit[1]), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}

/** Every entry of every sitemap shard (what a crawler reads through robots.txt). */
async function allSitemapEntries() {
  const ids = await generateSitemaps();
  const shards = await Promise.all(ids.map(({ id }) => sitemap({ id })));
  return shards.flat();
}

/** The [id] route param of a question's canonical URL (/cau-hoi/<slug>-<uuid>). */
function questionParam(id: string, stem: string): string {
  return decodeURIComponent(questionHref(id, stem).slice("/cau-hoi/".length));
}

const QUESTION_STEM = "Tính $P(A \\mid B)$ biết $\\href{javascript:alert(1)}{x}$ và $P(A)=0.4$.";

const TREE_TOAN_12 = {
  versions: [
    {
      id: "ver-toan-12",
      code: "kntt-toan-12",
      title: "Toán 12 — Kết nối tri thức",
      subject_code: "MATH",
      grade_level: 12,
      nodes: [
        { id: "ch-6", code: "c6", title: "Chương 6: Xác suất có điều kiện", parent_id: null, sort_order: 6 },
        { id: "les-19", code: "c6.b19", title: "Bài 19: Công thức Bayes", parent_id: "ch-6", sort_order: 2 },
        { id: "les-18", code: "c6.b18", title: "Bài 18: Xác suất có điều kiện", parent_id: "ch-6", sort_order: 1 },
        { id: "ch-7", code: "c7", title: "Chương 7: Tích phân", parent_id: null, sort_order: 7 },
      ],
    },
    { id: "ver-li-10", code: "kntt-vat-li-10", title: "Vật lí 10", subject_code: "PHYSICS", grade_level: 10, nodes: [] },
  ],
};

const LESSONS = {
  items: [
    {
      id: "c-1", slug: "bayes-dang-1", title: "Dạng 1: Xét nghiệm y sinh", content_type: "LESSON", access_tier: "FREE",
      curriculum_node_id: "les-19", primary_taxonomy_node_id: "tax-bayes-1",
    },
    {
      id: "c-2", slug: "bayes-dang-2", title: "Dạng 2: Dây chuyền sản xuất", content_type: "LESSON", access_tier: "FREE",
      curriculum_node_id: "les-19", primary_taxonomy_node_id: "tax-bayes-2",
    },
    {
      id: "c-0", slug: "xac-suat-dk", title: "Xác suất có điều kiện cơ bản", content_type: "LESSON", access_tier: "FREE",
      curriculum_node_id: "les-18", primary_taxonomy_node_id: "tax-dk",
    },
    {
      id: "c-pro", slug: "bayes-pro", title: "Chuyên đề PRO", content_type: "LESSON", access_tier: "STUDENT_PRO",
      curriculum_node_id: "les-19", primary_taxonomy_node_id: "tax-bayes-1",
    },
  ],
  next_cursor: null,
  has_more: false,
};

function questionPayload(qId: string, answer: { correct_answer: unknown; solution_summary: string | null }) {
  return {
    question: {
      id: qId,
      stable_code: "SYS-SEED-88",
      item_type: "SINGLE_CHOICE",
      difficulty_level: "VD",
      exam_framework_tags: ["THPTQG_2025"],
      publication_status: "PUBLISHED",
      visibility_scope: "SYSTEM_PUBLIC",
      curriculum_node_id: "les-19",
      primary_taxonomy_node_id: "tax-bayes-2",
    },
    shown_version: {
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccc88",
      version_no: 1,
      stem: { text: QUESTION_STEM },
      options: [
        { key: "A", text: "$\\frac{7}{10}$" },
        { key: "B", text: "$\\frac{1}{2}$" },
        { key: "C", text: "$\\frac{3}{5}$" },
        { key: "D", text: "$\\frac{2}{5}$" },
      ],
    },
    stimulus: null,
    ...answer,
  };
}

describe("Programmatic SEO Question Page (/cau-hoi/[id])", () => {
  it("renders the FREE answer box, QAPage acceptedAnswer, a BreadcrumbList and the real lesson of the topic", async () => {
    const qId = "dddddddd-dddd-4ddd-8ddd-dddddddddd88";
    const fetchMock = routedFetch([
      [
        `/api/v1/questions/published/${qId}`,
        questionPayload(qId, {
          correct_answer: { correct_option: "B" },
          solution_summary: "Ta có $P(B) = 0{,}38$.\nVậy $P(A \\mid B) = \\frac{1}{2}$.",
        }),
      ],
      ["/api/v1/content/published", LESSONS],
      ["/api/v1/curriculum/public/tree", TREE_TOAN_12],
    ]);
    vi.stubGlobal("fetch", fetchMock);

    const param = questionParam(qId, QUESTION_STEM);
    expect(param).toMatch(new RegExp(`^tinh-p-a-.*-${qId}$`));
    const meta = await generateQuestionMetadata({ params: Promise.resolve({ id: param }) });
    expect(String(meta.title)).toContain("Đáp án & lời giải");
    expect(String(meta.description)).toContain("Tính $P(A");
    expect(meta.alternates?.canonical).toBe(`/cau-hoi/${param}`);

    // an old /cau-hoi/<uuid> link is a permanent (308) redirect to the readable URL
    await expect(PublicQuestionPage({ params: Promise.resolve({ id: qId }) })).rejects.toMatchObject({
      digest: expect.stringMatching(new RegExp(`/cau-hoi/${param};308`)),
    });

    const { container } = render(await PublicQuestionPage({ params: Promise.resolve({ id: param }) }));
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(`/api/v1/questions/published/${qId}`),
      expect.objectContaining({ next: { revalidate: 300 } }),
    );
    for (const call of fetchMock.mock.calls) {
      const headers = ((call[1] as RequestInit | undefined)?.headers ?? {}) as Record<string, string>;
      expect(headers.Authorization ?? headers.authorization).toBeUndefined();
    }

    expect(screen.getByTestId("cau-hoi-option-A")).toBeTruthy();
    expect(screen.getByTestId("cau-hoi-answer-box")).toBeTruthy();
    expect(screen.getByTestId("cau-hoi-correct-answer").textContent).toContain("B");
    expect(screen.getByTestId("cau-hoi-solution").textContent).toContain("Ta có");
    // the lesson of the question's own Dạng (taxonomy node), not a guessed Bayes page
    expect(screen.getByTestId("cau-hoi-cta-hoc-lieu").getAttribute("href")).toBe("/hoc-lieu/bayes-dang-2");
    expect(screen.getByTestId("cau-hoi-topic-link").textContent).toBe("Dạng 2: Dây chuyền sản xuất");
    expect(container.innerHTML).not.toContain("/hoc-lieu/cong-thuc-bayes");

    // XSS blocked inside SafeKatexText
    expect(container.querySelector('[data-katex-blocked="true"]')).toBeTruthy();
    expect(container.innerHTML).not.toContain("javascript:alert(1)");

    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent || "{}") as {
      "@graph": Array<Record<string, unknown>>;
    };
    const qa = ld["@graph"].find((g) => g["@type"] === "QAPage") as {
      mainEntity: { answerCount: number; acceptedAnswer?: { "@type": string; text: string } };
    };
    expect(qa.mainEntity.answerCount).toBe(1);
    expect(qa.mainEntity.acceptedAnswer?.["@type"]).toBe("Answer");
    expect(qa.mainEntity.acceptedAnswer?.text).toContain("Đáp án: B.");
    const crumbs = ld["@graph"].find((g) => g["@type"] === "BreadcrumbList") as {
      itemListElement: Array<{ position: number; name: string; item: string }>;
    };
    expect(crumbs.itemListElement.map((i) => i.item.replace(/^https?:\/\/[^/]+/, ""))).toEqual([
      "/",
      "/cau-hoi",
      "/hoc-lieu/bayes-dang-2",
      `/cau-hoi/${param}`,
    ]);
  });

  it("shows no answer box and answerCount 0 while the answer is locked (in an open exam)", async () => {
    const qId = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeee01";
    vi.stubGlobal(
      "fetch",
      routedFetch([
        [`/api/v1/questions/published/${qId}`, questionPayload(qId, { correct_answer: null, solution_summary: null })],
        ["/api/v1/content/published", LESSONS],
        ["/api/v1/curriculum/public/tree", TREE_TOAN_12],
      ]),
    );
    const { container } = render(
      await PublicQuestionPage({ params: Promise.resolve({ id: questionParam(qId, QUESTION_STEM) }) }),
    );
    expect(screen.queryByTestId("cau-hoi-answer-box")).toBeNull();
    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent || "{}") as {
      "@graph": Array<{ "@type": string; mainEntity?: { answerCount: number; acceptedAnswer?: unknown } }>;
    };
    const qa = ld["@graph"].find((g) => g["@type"] === "QAPage")!;
    expect(qa.mainEntity?.answerCount).toBe(0);
    expect(qa.mainEntity?.acceptedAnswer).toBeUndefined();
  });

  it("answers a real HTTP 404 (notFound) for an unknown question, a 5xx for an outage, and no Bayes demo", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "not found" }), { status: 404 })));
    await expect(PublicQuestionPage({ params: Promise.resolve({ id: "demo-q-bayes-1" }) })).rejects.toMatchObject({
      digest: expect.stringContaining("404"),
    });
    await expect(generateQuestionMetadata({ params: Promise.resolve({ id: "missing" }) })).rejects.toMatchObject({
      digest: expect.stringContaining("404"),
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("ECONNREFUSED");
      }),
    );
    await expect(
      PublicQuestionPage({ params: Promise.resolve({ id: "cau-hoi-bat-ky-ffffffff-ffff-4fff-8fff-ffffffffff01" }) }),
    ).rejects.toThrow(/unavailable/);
  });
});

describe("robots.ts & sitemap.ts", () => {
  it("generates robots.txt rules allowing public SEO paths, blocking studio/admin/api/search and listing every sitemap shard", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("network down");
      }),
    );
    const config = await robots();
    const rules = Array.isArray(config.rules) ? config.rules : [config.rules];
    expect(rules[0]?.allow).toEqual(expect.arrayContaining(["/", "/hoc-lieu/", "/cau-hoi/", "/de-thi"]));
    expect(rules[0]?.disallow).toEqual(expect.arrayContaining(["/studio/", "/admin/", "/api/", "/tim-kiem"]));
    const maps = (Array.isArray(config.sitemap) ? config.sitemap : [config.sitemap]).map(String);
    // generateSitemaps writes no index file: robots.txt names each shard (core, papers, lessons 100+k, questions 1000+k)
    expect(maps.map((u) => u.replace(/^https?:\/\/[^/]+/, ""))).toEqual([
      "/sitemap/0.xml",
      "/sitemap/1.xml",
      "/sitemap/100.xml",
      "/sitemap/1000.xml",
    ]);
  });

  it("generates dynamic sitemap.xml via cursor-paginated public content & question endpoints without auth headers", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = new URL(String(input));

      if (url.pathname === "/api/v1/content/published") {
        const cursor = url.searchParams.get("cursor");
        if (!cursor) {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: "c1",
                  slug: "ham-so-bac-ba-luyen-thi",
                  title: "Hàm số bậc ba",
                  access_tier: "FREE",
                  created_at: "2026-11-18T10:00:00Z",
                },
                {
                  id: "c-pro",
                  slug: "bo-de-pro-tra-phi",
                  title: "Bộ đề PRO trả phí",
                  access_tier: "PRO",
                  created_at: "2026-11-18T11:00:00Z",
                },
              ],
              next_cursor: "content-page-2",
              has_more: true,
              limit: 500,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (cursor === "content-page-2") {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: "c2",
                  slug: "tich-phan-co-ban-toan-12",
                  title: "Tích phân cơ bản",
                  access_tier: "FREE",
                  created_at: "2026-11-19T10:00:00Z",
                },
              ],
              next_cursor: null,
              has_more: false,
              limit: 500,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
      }

      if (url.pathname === "/api/v1/questions/published") {
        const cursor = url.searchParams.get("cursor");
        if (!cursor) {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa99",
                  stable_code: "Q_001",
                  stem_excerpt: "Hàm số đồng biến trên khoảng nào?",
                  item_type: "SINGLE_CHOICE",
                  difficulty_level: "TH",
                  created_at: "2026-11-18T12:00:00Z",
                },
              ],
              next_cursor: "question-page-2",
              has_more: true,
              limit: 500,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (cursor === "question-page-2") {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbb02",
                  stable_code: "Q_002",
                  item_type: "SINGLE_CHOICE",
                  difficulty_level: "VD",
                  created_at: "2026-11-19T12:00:00Z",
                },
              ],
              next_cursor: null,
              has_more: false,
              limit: 500,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
      }

      if (url.pathname === "/api/v1/assessments/published") {
        // the real endpoint's bound: a larger page is a 422
        if (Number(url.searchParams.get("limit")) > 200) return new Response("{}", { status: 422 });
        return new Response(
          JSON.stringify({
            items: [{ id: "p1", slug: "de-thi-thu-toan-12-de-1", created_at: "2026-11-20T00:00:00Z" }],
            next_cursor: null,
            has_more: false,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.pathname === "/api/v1/curriculum/public/tree") {
        return new Response(
          JSON.stringify({
            versions: [
              { id: "v-chem-12", code: "KNTT_CHEM_12", subject_code: "CHEMISTRY", grade_level: 12 },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("{}", { status: 404 });
    });

    vi.stubGlobal("fetch", fetchMock);

    const entries = await allSitemapEntries();
    const urls = entries.map((e) => e.url);

    // Core fallback + directory indexes + subject pages + both pages of FREE published content and questions (PRO content excluded)
    expect(urls.some((u) => u.endsWith("/hoc-lieu"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/cau-hoi"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/mon/toan-12"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/mon/hoa-hoc-12"))).toBe(true);
    // no made-up URL: a lesson or question is listed only when the backend lists it (a fake one would be a 404)
    expect(urls.some((u) => u.endsWith("/hoc-lieu/cong-thuc-bayes"))).toBe(false);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/ham-so-bac-ba-luyen-thi"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/tich-phan-co-ban-toan-12"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/bo-de-pro-tra-phi"))).toBe(false);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/bo-de-thptqg-2025-pro"))).toBe(false);
    expect(urls.some((u) => u.endsWith("/cau-hoi/ham-so-dong-bien-tren-khoang-nao-aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa99"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/de-thi"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/de-thi/de-thi-thu-toan-12-de-1"))).toBe(true);
    // no URL twice across shards
    expect(new Set(urls).size).toBe(urls.length);
    expect(urls.some((u) => u.endsWith("/cau-hoi/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbb02"))).toBe(true);

    // Followed pagination on both public endpoints and never sent Authorization header
    const calledUrls = fetchMock.mock.calls.map(([u]) => String(u));
    expect(calledUrls.some((u) => u.includes("/api/v1/content/published?limit=500"))).toBe(true);
    expect(calledUrls.some((u) => u.includes("cursor=content-page-2"))).toBe(true);
    expect(calledUrls.some((u) => u.includes("/api/v1/questions/published?limit=500"))).toBe(true);
    expect(calledUrls.some((u) => u.includes("cursor=question-page-2"))).toBe(true);
    for (const [, init] of fetchMock.mock.calls) {
      const headers = ((init as RequestInit | undefined)?.headers ?? {}) as Record<string, string>;
      expect(headers.Authorization ?? headers.authorization).toBeUndefined();
    }
  });

  it("remains resilient on partial endpoint failure and complete backend outage", async () => {
    // Partial failure: content succeeds, questions fails with 500
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/v1/content/published")) {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: "c1",
                  slug: "dao-ham-toan-11",
                  access_tier: "FREE",
                  created_at: "2026-11-19T00:00:00Z",
                },
              ],
              next_cursor: null,
              has_more: false,
              limit: 500,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({ detail: "server error" }), { status: 500 });
      }),
    );

    const partialEntries = await allSitemapEntries();
    const partialUrls = partialEntries.map((e) => e.url);
    expect(partialUrls.some((u) => u.endsWith("/hoc-lieu/dao-ham-toan-11"))).toBe(true);
    expect(partialUrls.some((u) => u.endsWith("/cau-hoi/demo-q-bayes-1"))).toBe(false);

    // Full outage: the indexes and the six SGK subject pages, nothing invented, and no throw
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("network down");
      }),
    );
    const offlineEntries = await allSitemapEntries();
    expect(offlineEntries.some((e) => e.url.endsWith("/hoc-lieu/mon/toan-12"))).toBe(true);
    expect(offlineEntries.some((e) => e.url.endsWith("/hoc-lieu/cong-thuc-bayes"))).toBe(false);
    expect(offlineEntries.some((e) => e.url.endsWith("/cau-hoi/demo-q-bayes-1"))).toBe(false);
  });
});

describe("Public SEO Directories (/hoc-lieu, /cau-hoi) & GROUP_STEM / Public Figures", () => {
  it("renders /hoc-lieu SSR directory: book series, subjects by grade, FREE items only, clean titles, CollectionPage JSON-LD, no auth header", async () => {
    const fetchMock = routedFetch([
      ["/api/v1/curriculum/public/tree", TREE_TOAN_12],
      ["/api/v1/content/published", {
        items: [
          { id: "c1", slug: "cong-thuc-bayes", title: "TO 24-ĐỢT 1-Công thức Bayes Toán 12.docx", content_type: "LESSON",
            access_tier: "FREE", created_at: "2026-11-18T00:00:00Z" },
          { id: "c2", slug: "de-thi-thu-thptqg-2025", title: "Đề thi thử THPTQG 2025 PDF", content_type: "DOCUMENT",
            access_tier: "FREE", created_at: "2026-11-19T00:00:00Z" },
          { id: "c-pro", slug: "bo-de-vip-pro", title: "Bộ đề VIP PRO", content_type: "EXAM_SET",
            access_tier: "PRO", created_at: "2026-11-19T00:00:00Z" },
        ],
        next_cursor: null, has_more: false, limit: 500,
      }],
    ]);  // prettier-ignore
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateStudyDirectoryMetadata({});
    expect(String(meta.title)).toContain("Kho học liệu");
    expect(meta.robots).toBeUndefined();
    const filteredMeta = await generateStudyDirectoryMetadata({ searchParams: Promise.resolve({ bo: "ctst" }) });
    expect(filteredMeta.robots).toEqual({ index: false, follow: true });

    const { container } = render(await StudyLibraryDirectoryPage({ searchParams: Promise.resolve({ type: "LESSON" }) }));
    for (const [, init] of fetchMock.mock.calls) {
      const headers = ((init as RequestInit | undefined)?.headers ?? {}) as Record<string, string>;
      expect(headers.Authorization ?? headers.authorization).toBeUndefined();
    }
    // KNTT is published; the other two series have no published tree yet
    expect(screen.getByTestId("hoc-lieu-series").textContent).toContain("Kết nối tri thức");
    expect(screen.getByTestId("hoc-lieu-series-pending-ctst")).toBeTruthy();
    expect(screen.getByTestId("hoc-lieu-series-pending-canh-dieu")).toBeTruthy();
    const subjects = screen.getByTestId("hoc-lieu-subjects");
    expect(subjects.textContent).toContain("Lớp 12");
    expect(subjects.querySelector('a[href="/hoc-lieu/mon/toan-12"]')).toBeTruthy();
    // FREE lessons only, filtered by type, and the Drive batch code / file extension stripped from the title
    const card = screen.getByTestId("hoc-lieu-card-cong-thuc-bayes");
    expect(card.textContent).toContain("Công thức Bayes Toán 12");
    expect(card.textContent).not.toContain("TO 24");
    expect(card.textContent).not.toContain(".docx");
    expect(screen.queryByTestId("hoc-lieu-card-de-thi-thu-thptqg-2025")).toBeNull();
    expect(screen.queryByTestId("hoc-lieu-card-bo-de-vip-pro")).toBeNull();

    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent || "{}") as {
      "@graph": Array<{ "@type": string }>;
    };
    expect(ld["@graph"].some((n) => n["@type"] === "CollectionPage")).toBe(true);

    // a backend outage is a 5xx, never an empty directory
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("backend down");
      }),
    );
    await expect(StudyLibraryDirectoryPage({ searchParams: Promise.resolve({}) })).rejects.toThrow(/unavailable/);
  });

  it("renders /cau-hoi with backend filters, stem excerpts, topic labels, CollectionPage JSON-LD and cursor pages", async () => {
    const page1 = {
      items: [
        {
          id: "q-1", stable_code: "SYS-SEED-1", item_type: "SINGLE_CHOICE", difficulty_level: "VD",
          stem_excerpt: "Cho hàm số $y = x^3 - 3x$. Số điểm cực trị là", curriculum_node_id: "les-19",
          primary_taxonomy_node_id: "tax-bayes-1",
        },
      ],
      next_cursor: "CUR2.sig",
      has_more: true,
      limit: 30,
    };
    const fetchMock = vi.fn(async (input?: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/v1/curriculum/public/tree")) return new Response(JSON.stringify(TREE_TOAN_12));
      if (url.includes("/api/v1/questions/published")) return new Response(JSON.stringify(page1));
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateQuestionDirectoryMetadata({});
    expect(String(meta.title)).toContain("Ngân hàng câu hỏi");
    expect(meta.robots).toBeUndefined();
    const filteredMeta = await generateQuestionDirectoryMetadata({
      searchParams: Promise.resolve({ type: "SINGLE_CHOICE" }),
    });
    expect(filteredMeta.robots).toEqual({ index: false, follow: true });

    const { container } = render(
      await PublicQuestionDirectoryPage({ searchParams: Promise.resolve({ type: "SINGLE_CHOICE", difficulty: "VD" }) }),
    );
    // the filters run in the backend (whole bank), not on one page
    const questionCall = fetchMock.mock.calls.map((c) => String(c[0])).find((u) => u.includes("/questions/published"))!;
    expect(questionCall).toContain("item_type=SINGLE_CHOICE");
    expect(questionCall).toContain("difficulty_level=VD");
    expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/api/v1/questions/published?"),
      expect.objectContaining({ next: { revalidate: 300 } }));  // prettier-ignore

    expect(screen.getByTestId("cau-hoi-card-q-1").textContent).toContain("Số điểm cực trị");
    expect(screen.getByTestId("cau-hoi-topic-q-1").textContent).toBe("Toán 12 · Bài 19: Công thức Bayes");
    const next = screen.getByTestId("cau-hoi-page-next").getAttribute("href")!;
    expect(next).toContain("cursor=CUR2.sig");
    expect(next).toContain("type=SINGLE_CHOICE");
    expect(screen.queryByTestId("cau-hoi-page-previous")).toBeNull();
    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent || "{}") as {
      "@graph": Array<{ "@type": string }>;
    };
    expect(ld["@graph"].some((n) => n["@type"] === "CollectionPage")).toBe(true);
    expect(ld["@graph"].some((n) => n["@type"] === "BreadcrumbList")).toBe(true);
    cleanup();

    // page 3 reached through page 2: "Trang trước" goes back to page 2, then page 2 back to page 1
    render(await PublicQuestionDirectoryPage({ searchParams: Promise.resolve({ cursor: "CUR3.sig", trail: "CUR2.sig" }) }));
    const previous = new URL(screen.getByTestId("cau-hoi-page-previous").getAttribute("href")!, "https://x.test");
    expect(previous.searchParams.get("cursor")).toBe("CUR2.sig");
    expect(previous.searchParams.get("trail")).toBeNull();
    expect(fetchMock.mock.calls.some((c) => String(c[0]).includes("cursor=CUR3.sig"))).toBe(true);
  });

  it("falls back to the first page for an expired cursor (422) and answers 5xx for an outage", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input?: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("cursor=")) return new Response("{}", { status: 422 });
        if (url.includes("/questions/published")) {
          return new Response(JSON.stringify({ items: [], next_cursor: null, has_more: false }));
        }
        return new Response(JSON.stringify({ versions: [] }));
      }),
    );
    render(await PublicQuestionDirectoryPage({ searchParams: Promise.resolve({ cursor: "OLD.sig" }) }));
    expect(screen.getByTestId("cau-hoi-directory-empty")).toBeTruthy();
    expect(screen.queryByTestId("cau-hoi-page-previous")).toBeNull();
    cleanup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("down");
      }),
    );
    await expect(PublicQuestionDirectoryPage({})).rejects.toThrow(/unavailable/);
  });

  it("renders GROUP_STEM stimulus and SSR public figure <img> pointing to /api/v1/questions/published/{id}/assets/{assetId}", async () => {
    const qId = "12345678-1234-4123-8123-1234567890ab";
    const assetId = "asset-fig-001";
    const fetchMock = vi.fn(async (_input?: RequestInfo | URL, _init?: RequestInit) =>
      new Response(
        JSON.stringify({
          question: {
            id: qId,
            stable_code: "GROUP_READ_01",
            item_type: "GROUP_STEM",
            difficulty_level: "VD",
            exam_framework_tags: ["THPTQG_2025"],
            publication_status: "PUBLISHED",
            visibility_scope: "SYSTEM_PUBLIC",
          },
          shown_version: {
            id: "ver-1",
            version_no: 1,
            stem: {
              text: "Quan sát đồ thị hàm số $y = f(x)$ ở hình bên.",
              media: [{ type: "image", asset_id: assetId, alt: "Đồ thị hàm số bậc ba" }],
            },
            options: [
              { key: "A", text: "$1$" },
              { key: "B", text: "$2$" },
            ],
          },
          stimulus: {
            id: "stim-1",
            stimulus_type: "PASSAGE",
            body: {
              text: "Đoạn văn đề dẫn chung cho nhóm câu hỏi đọc hiểu hàm số.",
            },
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const element = await PublicQuestionPage({
      params: Promise.resolve({ id: questionParam(qId, "Quan sát đồ thị hàm số $y = f(x)$ ở hình bên.") }),
    });
    render(element);

    expect(screen.getByTestId("cau-hoi-stimulus").textContent).toContain(
      "Đoạn văn đề dẫn chung cho nhóm câu hỏi đọc hiểu hàm số.",
    );
    const img = screen.getByTestId(`cau-hoi-public-figure-${assetId}`) as HTMLImageElement;
    expect(img.getAttribute("src")).toBe(
      `/api/v1/questions/published/${qId}/assets/${assetId}`,
    );
    expect(img.getAttribute("alt")).toBe("Đồ thị hàm số bậc ba");
    // Must not issue any authenticated /api/v1/assets/ fetch
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes("/api/v1/assets/")),
    ).toBe(false);
  });

  it("renders /hoc-lieu/mon/[code] from the real SGK tree with crawlable lesson links and no other subject's lessons", async () => {
    const fetchMock = routedFetch([
      ["/api/v1/curriculum/public/tree", TREE_TOAN_12],
      ["/api/v1/content/published", {
        ...LESSONS,
        items: [
          ...LESSONS.items,
          // a lesson of another subject (its node is not in Toán 12): never shown here, whatever its title says
          { id: "c-li", slug: "toan-12-dong-luc-hoc", title: "Toán 12 động lực học", content_type: "LESSON",
            access_tier: "FREE", curriculum_node_id: "node-of-vat-li", primary_taxonomy_node_id: null },
        ],
      }],
    ]);  // prettier-ignore
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateSubjectCurriculumMetadata({ params: Promise.resolve({ code: "toan-12" }) });
    expect(String(meta.title)).toContain("Toán 12");
    expect(meta.alternates?.canonical).toBe("/hoc-lieu/mon/toan-12");

    const { container } = render(await SubjectCurriculumSeoPage({ params: Promise.resolve({ code: "toan-12" }) }));
    expect(screen.getByTestId("mon-seo-main").textContent).toContain("Toán 12 — Kết nối tri thức");
    // Bài 19 links to its first lesson and lists each Dạng; Bài 18 to its own; the chapter without lessons says so
    const bai19 = screen.getByTestId("mon-lesson-les-19");
    const hrefs = Array.from(bai19.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(["/hoc-lieu/bayes-dang-1", "/hoc-lieu/bayes-dang-1", "/hoc-lieu/bayes-dang-2"]);
    expect(screen.getByTestId("mon-lesson-les-18").querySelector("a")?.getAttribute("href")).toBe("/hoc-lieu/xac-suat-dk");
    expect(screen.getByTestId("mon-chapter-c7").textContent).toContain("Đang cập nhật");
    expect(container.innerHTML).not.toContain("bayes-pro");
    expect(container.innerHTML).not.toContain("toan-12-dong-luc-hoc");
    // Bài 18 comes before Bài 19 (sort_order), whatever order the tree lists them in
    const lessonOrder = Array.from(container.querySelectorAll('[data-testid^="mon-lesson-"]')).map((el) =>
      el.getAttribute("data-testid"),
    );
    expect(lessonOrder).toEqual(["mon-lesson-les-18", "mon-lesson-les-19"]);

    for (const [, init] of fetchMock.mock.calls) {
      const headers = ((init as RequestInit | undefined)?.headers ?? {}) as Record<string, string>;
      expect(headers.Authorization ?? headers.authorization).toBeUndefined();
    }
    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent || "{}") as {
      "@graph": Array<{ "@type": string }>;
    };
    expect(ld["@graph"].some((n) => n["@type"] === "CollectionPage")).toBe(true);
  });

  it("answers a real 404 (notFound) for an unknown subject and a 5xx when the tree cannot be read", async () => {
    vi.stubGlobal("fetch", routedFetch([["/api/v1/curriculum/public/tree", TREE_TOAN_12], ["/api/v1/content/published", LESSONS]]));
    await expect(SubjectCurriculumSeoPage({ params: Promise.resolve({ code: "mon-khong-ton-tai" }) })).rejects.toMatchObject({
      digest: expect.stringContaining("404"),
    });  // prettier-ignore
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("backend down");
      }),
    );
    await expect(SubjectCurriculumSeoPage({ params: Promise.resolve({ code: "vat-li-12" }) })).rejects.toThrow(/unavailable/);
  });

  it("builds the lesson page from the real SGK tree: sidebar links, Bài trước / Bài sau, practice questions, breadcrumb", async () => {
    const fetchMock = routedFetch([
      ["/api/v1/content/by-slug/bayes-dang-1", {
        item: { id: "c-1", slug: "bayes-dang-1", content_type: "LESSON", access_tier: "FREE",
                curriculum_node_id: "les-19", primary_taxonomy_node_id: "tax-bayes-1" },
        version: { title: "Dạng 1: Xét nghiệm y sinh", summary_md: "Xác suất hậu nghiệm $P(A \\mid B)$.",
                   blocks: [{ block_order: 0, block_type: "THEORY_SUMMARY", payload_json: { text: "Lý thuyết Bayes" } }] },
        has_pdf: false,
      }],
      ["taxonomy_node_id=tax-bayes-1", {
        items: [{ id: "q-77", stable_code: "SYS-SEED-77", item_type: "SINGLE_CHOICE", difficulty_level: "TH",
                  stem_excerpt: "Một xét nghiệm có độ nhạy $0{,}9$" }],
        next_cursor: null, has_more: false,
      }],
      ["/api/v1/curriculum/public/tree", TREE_TOAN_12],
      ["/api/v1/content/published", LESSONS],
    ]);  // prettier-ignore
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(
      await StudyDocumentPage({ params: Promise.resolve({ slug: "bayes-dang-1" }), searchParams: Promise.resolve({}) }),
    );
    // the sidebar is the subject's own tree, every published lesson a real link; no Bayes demo tree
    const sidebar = screen.getByTestId("workspace1-curriculum-sidebar");
    expect(sidebar.textContent).toContain("Chương 6: Xác suất có điều kiện");
    expect(sidebar.textContent).not.toContain("Phân xưởng sản xuất nhiều dây chuyền");
    expect(screen.getByTestId("study-tree-link-content-c-2").getAttribute("href")).toBe("/hoc-lieu/bayes-dang-2");
    expect(screen.getByTestId("study-tree-link-content-c-1").getAttribute("aria-current")).toBe("page");
    // compact by default: a chapter without any published lesson is hidden until the reader asks for the full TOC
    expect(screen.queryByTestId("study-tree-empty-ch-7")).toBeNull();
    fireEvent.click(screen.getByTestId("tree-only-with-content"));
    expect(screen.getByTestId("study-tree-empty-ch-7").textContent).toContain("Chưa có nội dung");
    // Bài trước / Bài sau in SGK order (Bài 18 before Bài 19), and the subject page
    expect(screen.getByTestId("lesson-nav-previous").getAttribute("href")).toBe("/hoc-lieu/xac-suat-dk");
    expect(screen.getByTestId("lesson-nav-next").getAttribute("href")).toBe("/hoc-lieu/bayes-dang-2");
    expect(screen.getByTestId("lesson-nav-subject").getAttribute("href")).toBe("/hoc-lieu/mon/toan-12");
    // the practice column holds the real questions of the Dạng, linked to their pages, not the 4 Bayes samples
    expect(screen.getByTestId("lesson-question-q-77").querySelector("a")?.getAttribute("href")).toBe(
      questionHref("q-77", "Một xét nghiệm có độ nhạy $0{,}9$"),
    );
    expect(screen.queryByTestId("workspace1-practice-tabs")).toBeNull();
    expect(container.textContent).not.toContain("Câu trắc nghiệm 1");
    // BreadcrumbList position 2 is the subject page, never /hoc-lieu/cong-thuc-bayes
    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent || "{}") as {
      "@graph": Array<{ "@type": string; itemListElement?: Array<{ position: number; item: string; name: string }> }>;
    };
    const crumbs = ld["@graph"].find((g) => g["@type"] === "BreadcrumbList")!.itemListElement!;
    expect(crumbs[1]?.item).toMatch(/\/hoc-lieu\/mon\/toan-12$/);
    expect(crumbs[1]?.name).toBe("Toán 12");
    expect(JSON.stringify(ld)).not.toContain("cong-thuc-bayes");
  });
});
