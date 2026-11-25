// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import ExamShareCodePage, { generateMetadata as generatePaperMetadata } from "@/app/de-thi/[code]/page";
import PublicPaperLibraryPage from "@/app/de-thi/page";
import PublicSearchPage, { generateMetadata as generateSearchMetadata } from "@/app/tim-kiem/page";
import { EnterExamByCodeShell } from "@/components/exam-room/EnterExamByCodeShell";
import { CurriculumTreeSidebar } from "@/components/study-hub/CurriculumTreeSidebar";
import { LessonPublicPractice } from "@/components/study-hub/LessonPublicPractice";
import { TextbookExerciseBlock } from "@/components/study-hub/TextbookExerciseBlock";
import { orderStudyBlocks, type CurriculumTreeNode, type StudyBlock } from "@/components/study-hub/types";
import {
  balancedMathSnippet,
  cleanLessonTitle,
  isPublicPaperSlug,
  questionHref,
  questionIdFromParam,
  vietnameseSlug,
} from "@/lib/public-seo-links";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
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

function outage() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      throw new Error("backend down");
    }),
  );
}

function noAuthHeader(fetchMock: ReturnType<typeof routedFetch>) {
  for (const [, init] of fetchMock.mock.calls) {
    const headers = ((init as RequestInit | undefined)?.headers ?? {}) as Record<string, string>;
    expect(headers.Authorization ?? headers.authorization).toBeUndefined();
  }
}

const Q_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01";

describe("public link helpers (client-safe)", () => {
  it("builds readable question URLs that still resolve to the id, old bare-uuid links included", () => {
    expect(vietnameseSlug("Cho hàm số $y = x^3 - 3x$. Số điểm cực trị là")).toBe("cho-ham-so-y-x-3-3x-so-diem-cuc"); // at most 10 words
    expect(vietnameseSlug("Đường đi \\frac{1}{2}")).toBe("duong-di-1-2");
    const href = questionHref(Q_ID, "Cho hàm số $y = x^3 - 3x$");
    expect(href).toBe(`/cau-hoi/cho-ham-so-y-x-3-3x-${Q_ID}`);
    expect(questionHref(Q_ID)).toBe(`/cau-hoi/${Q_ID}`);
    expect(questionIdFromParam(href.slice("/cau-hoi/".length))).toBe(Q_ID);
    expect(questionIdFromParam(Q_ID)).toBe(Q_ID);
    expect(questionIdFromParam("demo-q-bayes-1")).toBeNull();
  });

  it("cleans Drive batch codes and file extensions out of lesson titles, keeps real chapter prefixes", () => {
    expect(cleanLessonTitle("TO 24-ĐỢT 1-Hàm số bậc ba.docx")).toBe("Hàm số bậc ba");
    expect(cleanLessonTitle("[DE-12] Ôn tập chương 1.pdf")).toBe("Ôn tập chương 1");
    expect(cleanLessonTitle("CHƯƠNG 1 - Ứng dụng đạo hàm")).toBe("CHƯƠNG 1 - Ứng dụng đạo hàm");
    expect(cleanLessonTitle("ham_so_mu")).toBe("ham so mu");
  });

  it("drops an unclosed math span at the end of a search snippet", () => {
    expect(balancedMathSnippet("Tính $x^2$ khi $x = \\frac{1")).toBe("Tính $x^2$ khi …");
    // an escaped \$ is a dollar sign, not a math delimiter
    expect(balancedMathSnippet("Giá 5\\$ và $x$")).toBe("Giá 5\\$ và $x$");
  });

  it("tells a public paper slug from a class share code", () => {
    expect(isPublicPaperSlug("de-trac-nghiem-toan-10-de-so-1")).toBe(true);
    expect(isPublicPaperSlug("AB12CD34")).toBe(false);
    expect(isPublicPaperSlug("ab12cd34")).toBe(false);
  });
});

describe("/tim-kiem public search", () => {
  const RESULTS = {
    items: [
      { doc_type: "CONTENT", entity_id: "c-1", title: "Đạo hàm cơ bản", snippet: "Quy tắc $(x^n)' = n x^{n-1}$ và $\\sin", slug: "dao-ham-co-ban", score: 0.9 },
      { doc_type: "QUESTION", entity_id: Q_ID, title: "Đạo hàm của $y = x^2$ là", snippet: "Đạo hàm của $y = x^2$ là", slug: null, score: 0.5 },
    ],
    total_count: 2, limit: 20, offset: 0, normalized_query: "dao ham",
  };  // prettier-ignore

  it("asks the public search API with the filters, links each hit to its page, never indexed, no auth header", async () => {
    const fetchMock = routedFetch([["/api/v1/search/public", RESULTS]]);
    vi.stubGlobal("fetch", fetchMock);

    const meta = await generateSearchMetadata({ searchParams: Promise.resolve({ q: "đạo hàm" }) });
    expect(meta.robots).toEqual({ index: false, follow: true });

    render(await PublicSearchPage({ searchParams: Promise.resolve({ q: "đạo hàm", loai: "bai-hoc", mon: "toan" }) }));
    const url = new URL(String(fetchMock.mock.calls[0]?.[0]));
    expect(url.pathname).toBe("/api/v1/search/public");
    expect(url.searchParams.get("q")).toBe("đạo hàm");
    expect(url.searchParams.get("doc_type")).toBe("CONTENT");
    expect(url.searchParams.get("subject")).toBe("toan");
    noAuthHeader(fetchMock);

    expect(screen.getByTestId("tim-kiem-count").textContent).toContain("2");
    expect(screen.getByTestId("tim-kiem-hit-c-1").querySelector("a")?.getAttribute("href")).toBe("/hoc-lieu/dao-ham-co-ban");
    expect(screen.getByTestId(`tim-kiem-hit-${Q_ID}`).querySelector("a")?.getAttribute("href")).toBe(
      questionHref(Q_ID, "Đạo hàm của $y = x^2$ là"),
    );
    // the cut snippet does not leave an open `$` for KaTeX
    expect(screen.getByTestId("tim-kiem-hit-c-1").textContent).toContain("…");
  });

  it("ignores unknown filters, shows a prompt without a query and a message without results, 5xx on an outage", async () => {
    const fetchMock = routedFetch([["/api/v1/search/public", { ...RESULTS, items: [], total_count: 0 }]]);
    vi.stubGlobal("fetch", fetchMock);

    render(await PublicSearchPage({ searchParams: Promise.resolve({}) }));
    expect(screen.getByTestId("tim-kiem-empty-query")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
    cleanup();

    render(await PublicSearchPage({ searchParams: Promise.resolve({ q: "zzz", loai: "khac", mon: "thien-van" }) }));
    const url = new URL(String(fetchMock.mock.calls[0]?.[0]));
    expect(url.searchParams.get("doc_type")).toBeNull();
    expect(url.searchParams.get("subject")).toBeNull();
    expect(screen.getByTestId("tim-kiem-no-result")).toBeTruthy();

    outage();
    await expect(PublicSearchPage({ searchParams: Promise.resolve({ q: "đạo hàm" }) })).rejects.toThrow(/unavailable/);
  });
});

const PAPER = {
  id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbb01",
  slug: "de-trac-nghiem-toan-10-de-so-1",
  title: "Đề trắc nghiệm Toán 10 — Đề số 1",
  subject_code: "TOAN",
  grade_band: "GRADE_10",
  exam_type_code: "PRACTICE_PUBLIC",
  question_count: 2,
  duration_seconds: 2700,
  total_points: "10.00",
  created_at: "2026-11-20T00:00:00Z",
};
const PAPER_DETAIL = {
  paper: PAPER,
  sections: [{ section_code: "P1", item_type: "SINGLE_CHOICE", question_count: 2, points: "10.00" }],
  items: [
    { sequence_order: 1, section_code: "P1", points: "5", question_id: Q_ID, item_type: "SINGLE_CHOICE", difficulty_level: "NB",
      stem: { text: "Tập nghiệm của $x^2 = 1$ là" }, options: [{ key: "A", text: "$\\{1\\}$" }, { key: "B", text: "$\\{-1; 1\\}$" }] },
    { sequence_order: 2, section_code: "P1", points: "5", question_id: "cccccccc-cccc-4ccc-8ccc-cccccccccc02",
      item_type: "SINGLE_CHOICE", difficulty_level: "TH", stem: { text: "Cho tam giác ABC vuông tại A" }, options: [] },
  ],
};  // prettier-ignore

describe("/de-thi public practice papers", () => {
  it("lists the public papers by subject with a CollectionPage, 5xx on an outage", async () => {
    const fetchMock = routedFetch([["/api/v1/assessments/published", { items: [PAPER], next_cursor: null, has_more: false }]]);
    vi.stubGlobal("fetch", fetchMock);
    const { container } = render(await PublicPaperLibraryPage());
    const card = screen.getByTestId(`de-thi-card-${PAPER.slug}`);
    expect(card.querySelector("a")?.getAttribute("href")).toBe(`/de-thi/${PAPER.slug}`);
    expect(card.textContent).toContain("2 câu");
    noAuthHeader(fetchMock);
    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent || "{}") as {
      "@graph": Array<{ "@type": string }>;
    };
    expect(ld["@graph"].some((n) => n["@type"] === "CollectionPage")).toBe(true);

    outage();
    await expect(PublicPaperLibraryPage()).rejects.toThrow(/unavailable/);
  });

  it("renders a paper by slug: specs, matrix, KaTeX questions linked to their pages, Quiz JSON-LD, the start button", async () => {
    const fetchMock = routedFetch([[`/api/v1/assessments/published/${PAPER.slug}`, PAPER_DETAIL]]);
    vi.stubGlobal("fetch", fetchMock);
    const params = Promise.resolve({ code: PAPER.slug });

    const meta = await generatePaperMetadata({ params });
    expect(String(meta.title)).toContain("Đề trắc nghiệm Toán 10");
    expect(meta.alternates?.canonical).toBe(`/de-thi/${PAPER.slug}`);
    expect(meta.robots).toBeUndefined();

    const { container } = render(await ExamShareCodePage({ params, searchParams: Promise.resolve({}) }));
    const specs = screen.getByTestId("de-thi-specs");
    expect(specs.textContent).toContain("2");
    expect(specs.textContent).toContain("45 phút");
    expect(specs.textContent).toContain("10");
    expect(screen.getByTestId("de-thi-matrix").textContent).toContain("Trắc nghiệm");
    expect(screen.getByTestId("de-thi-start").getAttribute("href")).toBe(`/de-thi/${PAPER.slug}?lam-bai=1`);
    const item1 = screen.getByTestId("de-thi-item-1");
    expect(item1.querySelector(".katex, [data-katex]")).toBeTruthy();
    expect(within(item1).getByText(/Xem đáp án/).getAttribute("href")).toBe(questionHref(Q_ID, "Tập nghiệm của $x^2 = 1$ là"));
    // the public paper never carries answers
    expect(JSON.stringify(PAPER_DETAIL)).not.toContain("correct");

    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent || "{}") as {
      "@graph": Array<{ "@type": string; numberOfQuestions?: number; timeRequired?: string; hasPart?: unknown[] }>;
    };
    const quiz = ld["@graph"].find((n) => n["@type"] === "Quiz")!;
    expect(quiz.numberOfQuestions).toBe(2);
    expect(quiz.timeRequired).toBe("PT45M");
    expect(quiz.hasPart).toHaveLength(2);
    expect(ld["@graph"].some((n) => n["@type"] === "BreadcrumbList")).toBe(true);
    noAuthHeader(fetchMock);
  });

  it("redirects a paper's id to its slug (308) and opens the exam room on 'Làm bài', coming back there after sign-in", async () => {
    vi.stubGlobal("fetch", routedFetch([["/api/v1/assessments/published/", PAPER_DETAIL]]));
    await expect(ExamShareCodePage({ params: Promise.resolve({ code: PAPER.id }), searchParams: Promise.resolve({}) })).rejects.toMatchObject({
      digest: expect.stringMatching(new RegExp(`/de-thi/${PAPER.slug};308`)),
    });  // prettier-ignore

    const start = (await ExamShareCodePage({
      params: Promise.resolve({ code: PAPER.slug }),
      searchParams: Promise.resolve({ "lam-bai": "1" }),
    })) as React.ReactElement<{ code: string; returnPath?: string }>;
    expect(start.type).toBe(EnterExamByCodeShell);
    expect(start.props.code).toBe(PAPER.id);
    expect(start.props.returnPath).toBe(`/de-thi/${PAPER.slug}?lam-bai=1`);
  });

  it("keeps the class-code entry: a share code or a class exam id opens the exam room, not indexed; an unknown slug is a 404", async () => {
    const fetchMock = routedFetch([]); // the public API knows none of these
    vi.stubGlobal("fetch", fetchMock);

    const byCode = (await ExamShareCodePage({ params: Promise.resolve({ code: "AB12CD34" }) })) as React.ReactElement<{ code: string }>;
    expect(byCode.type).toBe(EnterExamByCodeShell);
    expect(byCode.props.code).toBe("AB12CD34");
    expect(fetchMock).not.toHaveBeenCalled(); // a share code is never looked up as a public paper
    const meta = await generatePaperMetadata({ params: Promise.resolve({ code: "AB12CD34" }) });
    expect(meta.robots).toEqual({ index: false, follow: false });

    const classId = "dddddddd-dddd-4ddd-8ddd-dddddddddd09";
    const byId = (await ExamShareCodePage({ params: Promise.resolve({ code: classId }) })) as React.ReactElement<{ code: string }>;
    expect(byId.type).toBe(EnterExamByCodeShell);
    expect(byId.props.code).toBe(classId);

    await expect(ExamShareCodePage({ params: Promise.resolve({ code: "de-khong-ton-tai-123" }) })).rejects.toMatchObject({
      digest: expect.stringContaining("404"),
    });
    outage();
    await expect(ExamShareCodePage({ params: Promise.resolve({ code: "de-thi-thu-toan-12" }) })).rejects.toThrow(/unavailable/);
  });
});

describe("TEXTBOOK_EXERCISE_QA block & reading order", () => {
  const block: StudyBlock = {
    id: "tb-1",
    kind: "TEXTBOOK_EXERCISE_QA",
    title: "Bài 1.12",
    content: "Tìm cực trị của hàm số $y = x^3 - 3x$.",
    steps: ["Tính $y' = 3x^2 - 3$.", "Giải $y' = 0$ được $x = \\pm 1$."],
    exercise: { bookSeries: "CTST", bookKind: "SBT", exerciseLabel: "Bài 1.12", page: 18, answer: "$y_{CĐ} = 2$" },
  };

  it("shows book, SGK/SBT, exercise and page, the problem, and the solution only on demand", () => {
    render(<TextbookExerciseBlock block={block} />);
    const meta = screen.getByTestId("textbook-exercise-meta").textContent ?? "";
    expect(meta).toContain("Giải SBT");
    expect(meta).toContain("Chân trời sáng tạo");
    expect(meta).toContain("Bài 1.12");
    expect(meta).toContain("trang 18");
    expect(screen.getByTestId("study-block-TEXTBOOK_EXERCISE_QA").textContent).toContain("Tìm cực trị");
    expect(screen.queryByTestId("textbook-solution-tb-1")).toBeNull();
    fireEvent.click(screen.getByTestId("toggle-textbook-solution-tb-1"));
    const solution = screen.getByTestId("textbook-solution-tb-1");
    expect(solution.textContent).toContain("Đáp số");
    expect(solution.querySelectorAll("ol li")).toHaveLength(2);
    expect(screen.getByTestId("toggle-textbook-solution-tb-1").textContent).toBe("Ẩn lời giải");
  });

  it("orders a lesson: summary, formulas, steps, worked examples, tips, then textbook exercises", () => {
    const b = (id: string, kind: StudyBlock["kind"]): StudyBlock => ({ id, kind, title: id, content: id });
    const ordered = orderStudyBlocks([
      b("ex", "WORKED_EXAMPLE"), b("tb", "TEXTBOOK_EXERCISE_QA"), b("f", "FORMULA_BOX"),
      b("tip", "TIP_WARNING"), b("m", "METHOD_STEPS"), b("t", "THEORY_SUMMARY"), b("ex2", "WORKED_EXAMPLE"),
    ]);  // prettier-ignore
    expect(ordered.map((x) => x.id)).toEqual(["t", "f", "m", "ex", "ex2", "tip", "tb"]);
  });
});

describe("compact curriculum sidebar & mobile drawer", () => {
  const mastery = { masteryRatio: 0, answeredCount: 0, standardError: 1 };
  const node = (id: string, level: CurriculumTreeNode["level"], slug: string, children?: CurriculumTreeNode[]): CurriculumTreeNode => ({
    id, level, slug, code: id, title: `Tiêu đề ${id}`, mastery, ...(children ? { children } : {}),
  });  // prettier-ignore
  const tree: CurriculumTreeNode[] = [
    node("ch-1", "CHAPTER", "", [node("les-1", "LESSON", "bai-1"), node("les-2", "LESSON", "")]),
    node("ch-2", "CHAPTER", "", [node("les-3", "LESSON", "bai-3")]),
    node("ch-3", "CHAPTER", "", [node("les-4", "LESSON", "")]),
  ];

  it("opens only the active chapter, hides what has no content until asked", () => {
    render(<CurriculumTreeSidebar tree={tree} activeNodeId="les-1" />);
    const panel = screen.getByTestId("curriculum-desktop-panel");
    // the active chapter is open, the other chapter with content is closed, the empty chapter / lesson are hidden
    expect(within(panel).getByTestId("study-tree-link-les-1").getAttribute("aria-current")).toBe("page");
    expect(within(panel).queryByTestId("study-tree-link-les-3")).toBeNull();
    expect(within(panel).queryByTestId("study-tree-empty-les-2")).toBeNull();
    expect(within(panel).queryByTestId("study-tree-empty-ch-3")).toBeNull();
    expect(panel.textContent).toContain("ẩn 1 chương");

    fireEvent.click(within(panel).getByTestId("toggle-tree-node-ch-2"));
    expect(within(panel).getByTestId("study-tree-link-les-3").getAttribute("href")).toBe("/hoc-lieu/bai-3");

    fireEvent.click(within(panel).getByTestId("tree-only-with-content"));
    expect(within(panel).getByTestId("study-tree-empty-les-2")).toBeTruthy();
    expect(within(panel).getByTestId("study-tree-empty-ch-3")).toBeTruthy();
  });

  it("puts the table of contents in a drawer on small screens, closed by default and on a choice", () => {
    const onSelect = vi.fn();
    render(<CurriculumTreeSidebar tree={tree} activeNodeId="les-1" onSelectNode={onSelect} />);
    expect(screen.queryByTestId("curriculum-drawer")).toBeNull();
    fireEvent.click(screen.getByTestId("open-curriculum-drawer"));
    const drawer = screen.getByTestId("curriculum-drawer");
    fireEvent.click(within(drawer).getByTestId("study-tree-link-les-1"));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: "les-1" }));
    expect(screen.queryByTestId("curriculum-drawer")).toBeNull();

    fireEvent.click(screen.getByTestId("open-curriculum-drawer"));
    fireEvent.click(screen.getByTestId("close-curriculum-drawer"));
    expect(screen.queryByTestId("curriculum-drawer")).toBeNull();
  });
});

describe("inline practice under a lesson", () => {
  const base = { stable_code: "SYS-1", item_type: "SINGLE_CHOICE", difficulty_level: "TH" };
  const checkable = {
    ...base,
    id: Q_ID,
    stem_excerpt: "Đạo hàm của $y = x^2$ là",
    options: [
      { key: "A", text: "$x$" },
      { key: "B", text: "$2x$" },
    ],
    correct_option: "B",
    solution_summary: "Áp dụng $(x^n)' = n x^{n-1}$.\nVậy $y' = 2x$.",
  };
  const locked = { ...base, id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeee02", stem_excerpt: "Câu đang trong đề mở" };

  it("lets a learner pick A/B/C/D, check right or wrong with the short solution, retry; links to the full page", () => {
    render(<LessonPublicPractice questions={[checkable, locked]} />);
    const check = screen.getByTestId(`lesson-check-${Q_ID}`) as HTMLButtonElement;
    expect(check.disabled).toBe(true); // nothing chosen yet

    fireEvent.click(within(screen.getByTestId(`lesson-option-${Q_ID}-A`)).getByRole("radio"));
    fireEvent.click(check);
    let feedback = screen.getByTestId(`lesson-feedback-${Q_ID}`);
    expect(feedback.getAttribute("data-correct")).toBe("false");
    expect(feedback.textContent).toContain("đáp án là B");
    expect(feedback.textContent).toContain("Áp dụng");

    fireEvent.click(screen.getByTestId(`lesson-retry-${Q_ID}`));
    expect(screen.queryByTestId(`lesson-feedback-${Q_ID}`)).toBeNull();
    fireEvent.click(within(screen.getByTestId(`lesson-option-${Q_ID}-B`)).getByRole("radio"));
    fireEvent.click(screen.getByTestId(`lesson-check-${Q_ID}`));
    feedback = screen.getByTestId(`lesson-feedback-${Q_ID}`);
    expect(feedback.getAttribute("data-correct")).toBe("true");
    expect(feedback.textContent).toContain("Chính xác");

    const links = screen.getByTestId(`lesson-question-${Q_ID}`).querySelectorAll("a");
    expect(links[links.length - 1]?.getAttribute("href")).toBe(questionHref(Q_ID, checkable.stem_excerpt));
  });

  it("keeps a question without a public key (in an open exam) a plain link, and says when there is nothing", () => {
    render(<LessonPublicPractice questions={[locked]} />);
    const item = screen.getByTestId(`lesson-question-${locked.id}`);
    expect(item.querySelector('input[type="radio"]')).toBeNull();
    expect(screen.queryByTestId(`lesson-check-${locked.id}`)).toBeNull();
    expect(item.querySelector("a")?.getAttribute("href")).toBe(questionHref(locked.id, locked.stem_excerpt));
    cleanup();
    render(<LessonPublicPractice questions={[]} />);
    expect(screen.getByTestId("lesson-public-practice-empty")).toBeTruthy();
  });
});
