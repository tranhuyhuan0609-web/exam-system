import { describe, expect, it } from "vitest";
import {
  bookChapters,
  buildBlueprintRequest,
  builderBlocker,
  cellKey,
  clampCount,
  describeExpected,
  draftToCells,
  draftTotal,
  overAskedCells,
  trueFalseAnswer,
  type BuilderState,
  type MatrixTree,
  type PublicCurriculumVersion,
} from "./practice-builder";

const version: PublicCurriculumVersion = {
  id: "v1",
  code: "kntt-toan-10",
  title: "Toán 10",
  subject_code: "MATH",
  grade_level: 10,
  nodes: [
    { id: "c10", code: "c10", title: "Chương 10", parent_id: null, sort_order: 3 },
    { id: "c2", code: "c2", title: "Chương 2", parent_id: null, sort_order: 2 },
    { id: "c1", code: "c1", title: "Chương 1", parent_id: null, sort_order: 1 },
    { id: "b2", code: "c1.b2", title: "Bài 2", parent_id: "c1", sort_order: 2 },
    { id: "b1", code: "c1.b1", title: "Bài 1", parent_id: "c1", sort_order: 1 },
    { id: "b3", code: "c2.b3", title: "Bài 3", parent_id: "c2", sort_order: 1 },
    { id: "b9", code: "c10.b9", title: "Bài 9", parent_id: "c10", sort_order: 1 },
  ],
};

const counts = (n: number) => ({
  total: n,
  by_type: { SINGLE_CHOICE: { NB: n, TH: 0, VD: 0, VDC: 0 }, CLUSTER_TRUE_FALSE: {}, SHORT_NUMERIC: {} },
});

const tree: MatrixTree = {
  curriculum_version_id: "v1",
  code: "kntt-toan-10",
  name: "Toán 10",
  subject_code: "MATH",
  grade_band: "GRADE_10",
  scope_lesson_ids: ["b1"],
  counts: counts(3),
  chapters: [
    {
      id: "c1",
      code: "c1",
      title: "Chương 1",
      counts: counts(3),
      lessons: [{ id: "b1", code: "c1.b1", title: "Bài 1", order_no: 1, counts: counts(3), skills: [] }],
    },
  ],
};

const baseState: BuilderState = {
  versionId: "v1",
  kind: "MIDTERM_PREP",
  lessonIds: [],
  cutoffId: "b3",
  source: "CUSTOM_MATRIX",
  random: {
    singleChoice: 12,
    trueFalse: 4,
    shortNumeric: 6,
    mix: { NB: 1, TH: 1, VD: 1, VDC: 1 },
    lessonIds: [],
    skillIds: [],
  },
  matrix: {},
  fillPolicy: "STRICT",
  delivery: "PRACTICE",
  durationMinutes: null,
  seed: null,
};

describe("practice builder", () => {
  it("orders chapters and lessons like the book, not by raw sort_order across chapters", () => {
    const chapters = bookChapters(version);
    expect(chapters.map((c) => c.code)).toEqual(["c1", "c2", "c10"]);
    expect(chapters[0]?.lessons.map((l) => l.code)).toEqual(["c1.b1", "c1.b2"]);
  });

  it("turns the drafted matrix into backend cells and never asks for more than the bank holds", () => {
    const draft = {
      [cellKey("b1", null, "SINGLE_CHOICE", "NB")]: 3,
      [cellKey("b1", "s1", "SINGLE_CHOICE", "NB")]: 1,
      [cellKey("b1", null, "SHORT_NUMERIC", "VD")]: 0,
    };
    expect(draftToCells(draft)).toEqual([
      { lesson_node_id: "b1", item_type: "SINGLE_CHOICE", difficulty_level: "NB", count: 3 },
      { lesson_node_id: "b1", skill_node_id: "s1", item_type: "SINGLE_CHOICE", difficulty_level: "NB", count: 1 },
    ]);
    expect(draftTotal(draft)).toBe(4);
    expect(overAskedCells(draft, tree)).toEqual(["Bài 1 · Trắc nghiệm (P.I) · NB"]);
    expect(clampCount("9", 3)).toBe(3);
    expect(clampCount("-2", 3)).toBe(0);
    expect(clampCount("abc", 3)).toBe(0);
  });

  it("builds the request the backend contract expects for each source and kind", () => {
    const custom = buildBlueprintRequest({ ...baseState, matrix: { [cellKey("b1", null, "SINGLE_CHOICE", "NB")]: 2 } });
    expect(custom).toMatchObject({
      exam_kind: "MIDTERM_PREP",
      source: "CUSTOM_MATRIX",
      cutoff_lesson_id: "b3",
      matrix: { source: "CUSTOM_MATRIX", curriculum_version_id: "v1", cells: [{ lesson_node_id: "b1", count: 2 }] },
    });
    expect(custom).not.toHaveProperty("random");

    const drill = buildBlueprintRequest({
      ...baseState,
      kind: "LESSON_DRILL",
      lessonIds: ["b1"],
      source: "RANDOM_BY_TOPIC",
      delivery: "TIMED",
      durationMinutes: 45,
    });
    expect(drill).toMatchObject({
      exam_kind: "LESSON_DRILL",
      lesson_node_ids: ["b1"],
      duration_minutes: 45,
      random: { single_choice_count: 12, true_false_count: 4, short_numeric_count: 6 },
    });
    expect(drill).not.toHaveProperty("cutoff_lesson_id");
    // every "dạng" by default; only the picked ones when the learner narrows it
    expect((drill.random as Record<string, unknown>).skill_node_ids).toBeUndefined();
    const bySkill = buildBlueprintRequest({
      ...baseState,
      kind: "LESSON_DRILL",
      lessonIds: ["b1"],
      source: "RANDOM_BY_TOPIC",
      random: { ...baseState.random, skillIds: ["s1"] },
    });
    expect(bySkill).toMatchObject({ random: { skill_node_ids: ["s1"] } });
  });

  it("explains in Vietnamese why a request cannot be sent yet", () => {
    expect(builderBlocker(baseState, tree)).toMatch(/chưa có câu/);
    expect(builderBlocker({ ...baseState, kind: "LESSON_DRILL" }, tree)).toMatch(/chọn ít nhất một bài/);
    const over = { [cellKey("b1", null, "SINGLE_CHOICE", "NB")]: 5 };
    expect(builderBlocker({ ...baseState, matrix: over }, tree)).toMatch(/Vượt số câu/);
    expect(builderBlocker({ ...baseState, matrix: over, fillPolicy: "RELAXED" }, tree)).toBeNull();
  });

  it("writes true/false sheets the way the server grades them and reads its key back", () => {
    expect(trueFalseAnswer({ a: true, b: false, c: true })).toBeNull();
    expect(trueFalseAnswer({ d: false, c: true, b: false, a: true })).toBe('{"a":true,"b":false,"c":true,"d":false}');
    expect(describeExpected("CLUSTER_TRUE_FALSE", '{"a":true,"b":false}')).toBe("a) Đúng · b) Sai");
    expect(describeExpected("SHORT_NUMERIC", "2,5")).toBe("2,5");
  });
});
