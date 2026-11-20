// @vitest-environment jsdom

import { cleanup, render, screen, waitFor } from "@testing-library/react";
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
import sitemap from "@/app/sitemap";
import { StudyHubShell } from "@/components/study-hub/StudyHubShell";
import { createDemoStudyDocument } from "@/components/study-hub/types";
import { buildSessionFromRawToken, clearAuthSession, setAuthSession } from "@/lib/auth-client";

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

  it("falls back cleanly to demo content when backend returns 404 or is offline, without crashing", async () => {
    const offlineFetch = vi.fn(async () => {
      throw new Error("ECONNREFUSED");
    });
    vi.stubGlobal("fetch", offlineFetch);

    const meta = await generateStudyMetadata({
      params: Promise.resolve({ slug: "cong-thuc-bayes" }),
    });
    expect(String(meta.title)).toContain("Công thức xác suất toàn phần và Công thức Bayes");

    const element = await StudyDocumentPage({
      params: Promise.resolve({ slug: "cong-thuc-bayes" }),
      searchParams: Promise.resolve({}),
    });
    render(element);
    expect(screen.getByTestId("workspace1-three-column-layout")).toBeTruthy();
    expect(screen.queryByTestId("workspace-loading-skeleton")).toBeNull();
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

describe("Programmatic SEO Question Page (/cau-hoi/[id])", () => {
  it("renders public question with XSS-safe KaTeX, QAPage JSON-LD, conversion CTA to /hoc-lieu, and Zero Answer Leak", async () => {
    const qId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa88";
    const fetchMock = vi.fn(async (_input?: RequestInfo | URL, _init?: RequestInit) => {
      return new Response(
        JSON.stringify({
          question: {
            id: qId,
            stable_code: "THPT_BAYES_SEO_88",
            item_type: "SINGLE_CHOICE",
            difficulty_level: "VD",
            exam_framework_tags: ["THPTQG_2025", "CONG_THUC_BAYES"],
            publication_status: "PUBLISHED",
            visibility_scope: "SYSTEM_PUBLIC",
          },
          shown_version: {
            id: "cccccccc-cccc-4ccc-8ccc-cccccccccc88",
            version_no: 1,
            stem: {
              text: "Tính $P(A \\mid B)$ biết $\\href{javascript:alert(1)}{x}$ và $P(A)=0.4$.",
            },
            options: [
              { key: "A", text: "$\\frac{7}{10}$" },
              { key: "B", text: "$\\frac{1}{2}$" },
              { key: "C", text: "$\\frac{3}{5}$" },
              { key: "D", text: "$\\frac{2}{5}$" },
            ],
          },
          topic_slug: "cong-thuc-bayes",
          topic_name: "Công thức Bayes (Toán 12)",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateQuestionMetadata({ params: Promise.resolve({ id: qId }) });
    expect(String(meta.title)).toContain("THPT_BAYES_SEO_88");

    const element = await PublicQuestionPage({ params: Promise.resolve({ id: qId }) });
    const { container } = render(element);

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(`/api/v1/questions/published/${qId}`),
      expect.objectContaining({ next: { revalidate: 300 } }),
    );
    const firstQuestionCallInit = fetchMock.mock.calls[0]?.[1] as RequestInit | undefined;
    const questionHeaders = (firstQuestionCallInit?.headers ?? {}) as Record<string, string>;
    expect(questionHeaders.Authorization ?? questionHeaders.authorization).toBeUndefined();

    expect(screen.getByTestId("cau-hoi-seo-main").textContent).toContain("THPT_BAYES_SEO_88");
    expect(screen.getByTestId("cau-hoi-option-A")).toBeTruthy();
    expect(screen.getByTestId("cau-hoi-option-D")).toBeTruthy();
    expect(screen.getByTestId("cau-hoi-cta-hoc-lieu").getAttribute("href")).toBe(
      "/hoc-lieu/cong-thuc-bayes",
    );
    expect(screen.getByTestId("cau-hoi-cta-hoc-lieu").textContent).toContain(
      "Làm ngay đề luyện tập cùng chuyên đề này",
    );

    // XSS blocked inside SafeKatexText
    expect(container.querySelector('[data-katex-blocked="true"]')).toBeTruthy();
    expect(container.innerHTML).not.toContain("javascript:alert(1)");

    // QAPage JSON-LD
    const ldScript = container.querySelector('script[type="application/ld+json"]');
    const qaLd = JSON.parse(ldScript!.textContent || "{}") as {
      "@type": string;
      mainEntity: { "@type": string; answerCount: number };
    };
    expect(qaLd["@type"]).toBe("QAPage");
    expect(qaLd.mainEntity["@type"]).toBe("Question");
    expect(qaLd.mainEntity.answerCount).toBe(0);
  });

  it("renders friendly empty/404 fallback state when question is not found", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "not found" }), { status: 404 })),
    );

    const meta = await generateQuestionMetadata({
      params: Promise.resolve({ id: "missing-question-404" }),
    });
    expect(String(meta.title)).toContain("Không tìm thấy");

    const element = await PublicQuestionPage({
      params: Promise.resolve({ id: "missing-question-404" }),
    });
    render(element);
    expect(screen.getByTestId("cau-hoi-not-found")).toBeTruthy();
    expect(screen.getByTestId("cau-hoi-fallback-study-link").getAttribute("href")).toBe(
      "/hoc-lieu/cong-thuc-bayes",
    );
  });
});

describe("robots.ts & sitemap.ts", () => {
  it("generates robots.txt rules allowing public SEO paths and blocking studio/admin/api", () => {
    const config = robots();
    const rules = Array.isArray(config.rules) ? config.rules : [config.rules];
    expect(rules[0]?.allow).toEqual(expect.arrayContaining(["/", "/hoc-lieu/", "/cau-hoi/"]));
    expect(rules[0]?.disallow).toEqual(expect.arrayContaining(["/studio/", "/admin/", "/api/"]));
    expect(String(config.sitemap)).toMatch(/\/sitemap\.xml$/);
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

    const entries = await sitemap();
    const urls = entries.map((e) => e.url);

    // Core fallback + directory indexes + subject pages + both pages of FREE published content and questions (PRO content excluded)
    expect(urls.some((u) => u.endsWith("/hoc-lieu"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/cau-hoi"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/mon/toan-12"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/mon/hoa-hoc-12"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/cong-thuc-bayes"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/ham-so-bac-ba-luyen-thi"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/tich-phan-co-ban-toan-12"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/bo-de-pro-tra-phi"))).toBe(false);
    expect(urls.some((u) => u.endsWith("/hoc-lieu/bo-de-thptqg-2025-pro"))).toBe(false);
    expect(urls.some((u) => u.endsWith("/cau-hoi/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa99"))).toBe(true);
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

    const partialEntries = await sitemap();
    const partialUrls = partialEntries.map((e) => e.url);
    expect(partialUrls.some((u) => u.endsWith("/hoc-lieu/dao-ham-toan-11"))).toBe(true);
    expect(partialUrls.some((u) => u.endsWith("/cau-hoi/demo-q-bayes-1"))).toBe(true);

    // Full offline fallback still emits core SEO slugs without throwing
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("network down");
      }),
    );
    const offlineEntries = await sitemap();
    expect(offlineEntries.some((e) => e.url.endsWith("/hoc-lieu/cong-thuc-bayes"))).toBe(true);
    expect(offlineEntries.some((e) => e.url.endsWith("/cau-hoi/demo-q-bayes-1"))).toBe(true);
  });
});

describe("Public SEO Directories (/hoc-lieu, /cau-hoi) & GROUP_STEM / Public Figures", () => {
  it("renders /hoc-lieu SSR directory with FREE items only, CollectionPage JSON-LD, type filter, and no auth header", async () => {
    const fetchMock = vi.fn(async (_input?: RequestInfo | URL, _init?: RequestInit) =>
      new Response(
        JSON.stringify({
          items: [
            {
              id: "c1",
              slug: "cong-thuc-bayes",
              title: "Công thức Bayes Toán 12",
              content_type: "LESSON",
              access_tier: "FREE",
              created_at: "2026-11-18T00:00:00Z",
            },
            {
              id: "c2",
              slug: "de-thi-thu-thptqg-2025",
              title: "Đề thi thử THPTQG 2025 PDF",
              content_type: "DOCUMENT",
              access_tier: "FREE",
              created_at: "2026-11-19T00:00:00Z",
            },
            {
              id: "c-pro",
              slug: "bo-de-vip-pro",
              title: "Bộ đề VIP PRO",
              content_type: "EXAM_SET",
              access_tier: "PRO",
              created_at: "2026-11-19T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
          limit: 500,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateStudyDirectoryMetadata();
    expect(String(meta.title)).toContain("Kho học liệu");

    const element = await StudyLibraryDirectoryPage({
      searchParams: Promise.resolve({ type: "LESSON" }),
    });
    const { container } = render(element);

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/content/published?limit=500"),
      expect.objectContaining({ next: { revalidate: 300 } }),
    );
    const callInit = fetchMock.mock.calls[0]?.[1] as RequestInit | undefined;
    const headers = (callInit?.headers ?? {}) as Record<string, string>;
    expect(headers.Authorization ?? headers.authorization).toBeUndefined();

    expect(screen.getByTestId("hoc-lieu-subject-strip").textContent).toContain("Toán 12");
    expect(screen.getByTestId("hoc-lieu-card-cong-thuc-bayes")).toBeTruthy();
    expect(screen.queryByTestId("hoc-lieu-card-de-thi-thu-thptqg-2025")).toBeNull();
    expect(screen.queryByTestId("hoc-lieu-card-bo-de-vip-pro")).toBeNull();
    expect(screen.getByTestId("hoc-lieu-count").textContent).toBe("1");

    const ldScript = container.querySelector('script[type="application/ld+json"]');
    const ld = JSON.parse(ldScript!.textContent || "{}") as {
      "@graph": Array<{ "@type": string }>;
    };
    expect(ld["@graph"].some((n) => n["@type"] === "CollectionPage")).toBe(true);
  });

  it("renders /cau-hoi SSR directory with type/difficulty filters, CollectionPage JSON-LD, and offline fallback", async () => {
    const fetchMock = vi.fn(async (_input?: RequestInfo | URL, _init?: RequestInit) =>
      new Response(
        JSON.stringify({
          items: [
            {
              id: "q-1",
              stable_code: "MATH12_VD_01",
              item_type: "SINGLE_CHOICE",
              difficulty_level: "VD",
              created_at: "2026-11-18T00:00:00Z",
            },
            {
              id: "q-2",
              stable_code: "MATH12_TH_02",
              item_type: "CLUSTER_TRUE_FALSE",
              difficulty_level: "TH",
              created_at: "2026-11-19T00:00:00Z",
            },
          ],
          next_cursor: null,
          has_more: false,
          limit: 500,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateQuestionDirectoryMetadata();
    expect(String(meta.title)).toContain("Ngân hàng câu hỏi");

    const element = await PublicQuestionDirectoryPage({
      searchParams: Promise.resolve({ type: "SINGLE_CHOICE", difficulty: "VD" }),
    });
    const { container } = render(element);

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/questions/published?limit=500"),
      expect.objectContaining({ next: { revalidate: 300 } }),
    );
    expect(screen.getByTestId("cau-hoi-card-q-1")).toBeTruthy();
    expect(screen.queryByTestId("cau-hoi-card-q-2")).toBeNull();
    expect(screen.getByTestId("cau-hoi-count").textContent).toBe("1");

    const ldScript = container.querySelector('script[type="application/ld+json"]');
    const ld = JSON.parse(ldScript!.textContent || "{}") as {
      "@graph": Array<{ "@type": string }>;
    };
    expect(ld["@graph"].some((n) => n["@type"] === "CollectionPage")).toBe(true);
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

    const element = await PublicQuestionPage({ params: Promise.resolve({ id: qId }) });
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

  it("renders /hoc-lieu/mon/[code] SSR subject landing page from public curriculum tree + FREE content without auth", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/v1/curriculum/public/tree")) {
        return new Response(
          JSON.stringify({
            versions: [
              {
                id: "ver-math-12",
                code: "KNTT_MATH_12",
                title: "Toán 12 — SGK Kết nối tri thức (Live)",
                subject_code: "MATH",
                grade_level: 12,
                nodes: [
                  { id: "ch1", code: "C01", title: "Chương I. Đạo hàm & Khảo sát hàm số", parent_id: null, sort_order: 1 },
                  { id: "b1", code: "C01_B01", title: "Bài 1. Tính đơn điệu của hàm số", parent_id: "ch1", sort_order: 1 },
                ],
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/content/published")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "c1",
                slug: "ham-so-toan-12",
                title: "Khảo sát hàm số Toán 12",
                content_type: "LESSON",
                access_tier: "FREE",
              },
              {
                id: "c-pro",
                slug: "de-vip-toan-12",
                title: "Đề VIP Toán 12",
                content_type: "EXAM_SET",
                access_tier: "PRO",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateSubjectCurriculumMetadata({
      params: Promise.resolve({ code: "toan-12" }),
    });
    expect(String(meta.title)).toContain("Toán 12");

    const element = await SubjectCurriculumSeoPage({
      params: Promise.resolve({ code: "toan-12" }),
    });
    const { container } = render(element);

    expect(screen.getByTestId("mon-seo-main").textContent).toContain("Toán 12 — SGK Kết nối tri thức (Live)");
    expect(screen.getByTestId("mon-chapter-C01").textContent).toContain("Bài 1. Tính đơn điệu của hàm số");
    expect(screen.getByTestId("mon-content-card-ham-so-toan-12")).toBeTruthy();
    expect(screen.queryByTestId("mon-content-card-de-vip-toan-12")).toBeNull();

    for (const [, init] of fetchMock.mock.calls) {
      const headers = ((init as RequestInit | undefined)?.headers ?? {}) as Record<string, string>;
      expect(headers.Authorization ?? headers.authorization).toBeUndefined();
    }

    const ldScript = container.querySelector('script[type="application/ld+json"]');
    const ld = JSON.parse(ldScript!.textContent || "{}") as {
      "@graph": Array<{ "@type": string }>;
    };
    expect(ld["@graph"].some((n) => n["@type"] === "CollectionPage")).toBe(true);
  });

  it("handles offline fallback for /hoc-lieu/mon/vat-li-12 and friendly 404 for unknown subject code", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("backend down");
      }),
    );

    const fallbackEl = await SubjectCurriculumSeoPage({
      params: Promise.resolve({ code: "vat-li-12" }),
    });
    render(fallbackEl);
    expect(screen.getByTestId("mon-seo-main").textContent).toContain("Vật lí 12");
    cleanup();

    const notFoundEl = await SubjectCurriculumSeoPage({
      params: Promise.resolve({ code: "mon-khong-ton-tai" }),
    });
    render(notFoundEl);
    expect(screen.getByTestId("mon-not-found")).toBeTruthy();
  });
});
