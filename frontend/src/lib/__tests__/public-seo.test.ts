import { describe, expect, it } from "vitest";
import {
  buildStudyTree,
  buildSubjectOutline,
  cursorPageLinks,
  findVersionBySlug,
  findVersionOfNode,
  formatCorrectAnswer,
  lessonBreadcrumbJsonLd,
  lessonForNodes,
  lessonNeighbors,
  lessonSequence,
  parseTrail,
  type PublicCurriculumVersion,
  type PublishedContentEntry,
  subjectSlugOf,
} from "@/lib/public-seo";

const VERSION: PublicCurriculumVersion = {
  id: "v",
  code: "kntt-toan-10",
  title: "Toán 10",
  subject_code: "MATH",
  grade_level: 10,
  nodes: [
    { id: "c2", code: "c2", title: "Chương 2", parent_id: null, sort_order: 2 },
    { id: "c1", code: "c1", title: "Chương 1", parent_id: null, sort_order: 1 },
    { id: "c1b2", code: "c1.b2", title: "Bài 2", parent_id: "c1", sort_order: 2 },
    { id: "c1b1", code: "c1.b1", title: "Bài 1", parent_id: "c1", sort_order: 1 },
  ],
};

const lesson = (id: string, node: string | null, title = id): PublishedContentEntry => ({
  id,
  slug: `slug-${id}`,
  title,
  content_type: "LESSON",
  access_tier: "FREE",
  curriculum_node_id: node,
  primary_taxonomy_node_id: `tax-${id}`,
});

describe("public SEO silo helpers", () => {
  it("files lessons under their SGK node, in SGK order, and chains Bài trước / Bài sau", () => {
    const contents = [lesson("x", "c1b2", "B"), lesson("y", "c1b1"), lesson("z", "c1b2", "A"), lesson("w", "other")];
    const outline = buildSubjectOutline(VERSION, contents);
    expect(outline.map((c) => c.node.id)).toEqual(["c1", "c2"]);
    expect(outline[0]!.lessons.map((l) => [l.node.id, l.contents.map((c) => c.id)])).toEqual([
      ["c1b1", ["y"]],
      ["c1b2", ["z", "x"]],
    ]);
    const sequence = lessonSequence(outline);
    expect(sequence.map((c) => c.id)).toEqual(["y", "z", "x"]);
    expect(lessonNeighbors(sequence, "slug-z")).toEqual({ previous: sequence[0], next: sequence[2] });
    expect(lessonNeighbors(sequence, "slug-w")).toEqual({ previous: null, next: null });

    const tree = buildStudyTree(outline);
    expect(tree[0]!.slug).toBe("slug-y");
    expect(tree[1]!.slug).toBe(""); // Chương 2 has nothing published yet
    expect(tree[0]!.children!.map((n) => n.id)).toEqual(["c1b1", "c1b2"]);
  });

  it("names subjects, finds versions and the lesson of a question's nodes", () => {
    expect(subjectSlugOf(VERSION)).toBe("toan-10");
    expect(subjectSlugOf({ code: "kntt-vat-li-12", subject_code: "PHYSICS", grade_level: 12 })).toBe("vat-li-12");
    expect(findVersionBySlug([VERSION], "TOAN-10")).toBe(VERSION);
    expect(findVersionBySlug([VERSION], "toan-11")).toBeNull();
    expect(findVersionOfNode([VERSION], "c1b2")).toBe(VERSION);
    const contents = [lesson("a", "c1b1", "Dạng 2"), lesson("b", "c1b1", "Dạng 1")];
    expect(lessonForNodes(contents, { taxonomyNodeId: "tax-a", curriculumNodeId: "c1b1" })?.id).toBe("a");
    expect(lessonForNodes(contents, { taxonomyNodeId: "tax-none", curriculumNodeId: "c1b1" })?.id).toBe("b");
    expect(lessonForNodes(contents, { curriculumNodeId: "nope" })).toBeNull();
    const crumbs = lessonBreadcrumbJsonLd("https://h2edu.vn", { slug: "s", title: "T" }, VERSION) as {
      itemListElement: Array<{ item: string }>;
    };
    expect(crumbs.itemListElement.map((i) => i.item)).toEqual([
      "https://h2edu.vn/",
      "https://h2edu.vn/hoc-lieu/mon/toan-10",
      "https://h2edu.vn/hoc-lieu/s",
    ]);
  });

  it("formats a public answer key for a reader", () => {
    expect(formatCorrectAnswer({ correct_option: "C" })).toBe("C");
    expect(formatCorrectAnswer({ statements: { b: false, a: true } })).toBe("a) Đúng · b) Sai");
    expect(formatCorrectAnswer({ value: "0.5" })).toBe("0,5");
    expect(formatCorrectAnswer({ drag_drop_answers: ["x", "y"] })).toBe("(1) x · (2) y");
    expect(formatCorrectAnswer({ rubric: "secret" })).toBeNull();
    expect(formatCorrectAnswer(null)).toBeNull();
  });

  it("walks cursor pages forward and back", () => {
    expect(cursorPageLinks(null, [], "C2")).toEqual({ previous: null, next: { cursor: "C2", trail: [] } });
    expect(cursorPageLinks("C2", [], "C3")).toEqual({
      previous: { cursor: null, trail: [] },
      next: { cursor: "C3", trail: ["C2"] },
    });
    expect(cursorPageLinks("C3", ["C2"], null)).toEqual({ previous: { cursor: "C2", trail: [] }, next: null });
    expect(parseTrail(" a, ,b ")).toEqual(["a", "b"]);
  });
});
