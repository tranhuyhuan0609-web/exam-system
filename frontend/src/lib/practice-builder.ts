/**
 * Student exam builder (/luyen-de): API types and pure helpers shared by the wizard and the practice page.
 *
 * Everything that reaches the backend is an `StudentPracticeBlueprintRequest` (app/contracts/practice_blueprint.py):
 * a random structure (counts per item type + difficulty mix) or an explicit matrix of cells
 * (lesson [, skill] × item type × level × count). The image import of phase 2 produces the same matrix.
 */

export type ExamKind = "LESSON_DRILL" | "MIDTERM_PREP" | "FINAL_PREP";
export type MatrixSource = "RANDOM_BY_TOPIC" | "CUSTOM_MATRIX" | "IMAGE_MATRIX_IMPORT";
export type DeliveryMode = "PRACTICE" | "TIMED";
export type StudentItemType = "SINGLE_CHOICE" | "CLUSTER_TRUE_FALSE" | "SHORT_NUMERIC";
export type Level = "NB" | "TH" | "VD" | "VDC";

export const ITEM_TYPES: readonly StudentItemType[] = ["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"];
export const LEVELS: readonly Level[] = ["NB", "TH", "VD", "VDC"];
export const MAX_CELL_QUESTIONS = 50;
export const MAX_PAPER_QUESTIONS = 100;

export const ITEM_TYPE_LABEL: Record<StudentItemType, string> = {
  SINGLE_CHOICE: "Trắc nghiệm (P.I)",
  CLUSTER_TRUE_FALSE: "Đúng/Sai (P.II)",
  SHORT_NUMERIC: "Trả lời ngắn (P.III)",
};
export const LEVEL_LABEL: Record<Level, string> = {
  NB: "Nhận biết",
  TH: "Thông hiểu",
  VD: "Vận dụng",
  VDC: "Vận dụng cao",
};
export const EXAM_KIND_LABEL: Record<ExamKind, string> = {
  LESSON_DRILL: "Luyện từng bài / chuyên đề",
  MIDTERM_PREP: "Ôn giữa kỳ (GK1 / GK2)",
  FINAL_PREP: "Ôn cuối kỳ / tổng hợp",
};

export interface StructurePreset {
  readonly key: string;
  readonly label: string;
  readonly singleChoice: number;
  readonly trueFalse: number;
  readonly shortNumeric: number;
  readonly minutes: number;
}

/** GDPT 2018 / THPT 2025+ structures (mirrors GDPT2018_PRESETS in the backend). */
export const STRUCTURE_PRESETS: readonly StructurePreset[] = [
  { key: "THPT_2025_MATH", label: "Chuẩn Toán 2025 (12 + 4 + 6)", singleChoice: 12, trueFalse: 4, shortNumeric: 6, minutes: 90 },
  { key: "THPT_2025_PHYSICS", label: "Chuẩn Lý 2025 (18 + 4 + 6)", singleChoice: 18, trueFalse: 4, shortNumeric: 6, minutes: 50 },
  { key: "MINI_15", label: "Kiểm tra 15 phút (8 + 2 + 2)", singleChoice: 8, trueFalse: 2, shortNumeric: 2, minutes: 15 },
];

// --- public curriculum tree (GET /api/v1/curriculum/public/tree) ---------------------------------------------------

export interface PublicCurriculumNode {
  readonly id: string;
  readonly code: string;
  readonly title: string;
  readonly parent_id: string | null;
  readonly sort_order: number;
}

export interface PublicCurriculumVersion {
  readonly id: string;
  readonly code: string;
  readonly title: string;
  readonly subject_code: string;
  readonly grade_level: number | string;
  readonly nodes: readonly PublicCurriculumNode[];
}

export interface BookChapter {
  readonly id: string;
  readonly code: string;
  readonly title: string;
  readonly lessons: readonly { readonly id: string; readonly code: string; readonly title: string }[];
}

function naturalKey(code: string): (string | number)[] {
  return code
    .split(/(\d+)/)
    .filter((p) => p !== "")
    .map((p) => (/^\d+$/.test(p) ? Number(p) : p.toLowerCase()));
}

function compareNodes(a: PublicCurriculumNode, b: PublicCurriculumNode): number {
  if (a.sort_order !== b.sort_order) return a.sort_order - b.sort_order;
  const ka = naturalKey(a.code);
  const kb = naturalKey(b.code);
  for (let i = 0; i < Math.max(ka.length, kb.length); i += 1) {
    const x = ka[i];
    const y = kb[i];
    if (x === undefined) return -1;
    if (y === undefined) return 1;
    if (x === y) continue;
    if (typeof x === "number" && typeof y === "number") return x - y;
    return String(x) < String(y) ? -1 : 1;
  }
  return 0;
}

/**
 * Chapters with their lessons in book order. `sort_order` restarts under each chapter, so lessons are only ever
 * compared with their siblings (same rule as the backend's `ordered_chapters`).
 */
export function bookChapters(version: PublicCurriculumVersion): BookChapter[] {
  const ids = new Set(version.nodes.map((n) => n.id));
  const children = new Map<string | null, PublicCurriculumNode[]>();
  for (const node of version.nodes) {
    const parent = node.parent_id && ids.has(node.parent_id) ? node.parent_id : null;
    const list = children.get(parent) ?? [];
    list.push(node);
    children.set(parent, list);
  }
  const roots = [...(children.get(null) ?? [])].sort(compareNodes);
  return roots
    .map((root) => {
      const kids = [...(children.get(root.id) ?? [])].sort(compareNodes);
      const lessons = kids.length > 0 ? kids : [];
      return {
        id: root.id,
        code: root.code,
        title: root.title,
        lessons: lessons.map((l) => ({ id: l.id, code: l.code, title: l.title })),
      };
    })
    .filter((ch) => ch.lessons.length > 0);
}

// --- matrix tree (GET /api/v1/practice-blueprints/matrix-tree) ------------------------------------------------------

export type CountsByType = Record<string, Record<string, number>>;

export interface Counts {
  readonly total: number;
  readonly by_type: CountsByType;
}

export interface MatrixSkill {
  readonly id: string | null;
  readonly code: string | null;
  readonly title: string | null;
  readonly counts: Counts;
}

export interface MatrixLesson {
  readonly id: string;
  readonly code: string;
  readonly title: string;
  readonly order_no: number;
  readonly counts: Counts;
  readonly skills: readonly MatrixSkill[];
}

export interface MatrixChapter {
  readonly id: string | null;
  readonly code: string;
  readonly title: string;
  readonly counts: Counts;
  readonly lessons: readonly MatrixLesson[];
}

export interface MatrixTree {
  readonly curriculum_version_id: string;
  readonly code: string;
  readonly name: string;
  readonly subject_code: string;
  readonly grade_band: string;
  readonly scope_lesson_ids: readonly string[];
  readonly counts: Counts;
  readonly chapters: readonly MatrixChapter[];
}

export function available(counts: Counts | undefined, itemType: StudentItemType, level: Level): number {
  return counts?.by_type?.[itemType]?.[level] ?? 0;
}

export function availableOfType(counts: Counts | undefined, itemType: StudentItemType): number {
  const levels = counts?.by_type?.[itemType];
  return levels ? Object.values(levels).reduce((a, b) => a + b, 0) : 0;
}

// --- the matrix the learner fills ----------------------------------------------------------------------------------

/** `${lessonId}|${skillId or "*"}|${itemType}|${level}` -> count (the backend's cell key). */
export type MatrixDraft = Record<string, number>;

export function cellKey(lessonId: string, skillId: string | null, itemType: StudentItemType, level: Level): string {
  return `${lessonId}|${skillId ?? "*"}|${itemType}|${level}`;
}

export interface MatrixCellSpec {
  lesson_node_id: string;
  skill_node_id?: string;
  item_type: StudentItemType;
  difficulty_level: Level;
  count: number;
}

export function draftToCells(draft: MatrixDraft): MatrixCellSpec[] {
  const cells: MatrixCellSpec[] = [];
  for (const [key, raw] of Object.entries(draft)) {
    const count = Math.floor(raw);
    if (!(count > 0)) continue;
    const [lesson, skill, itemType, level] = key.split("|");
    if (!lesson || !skill || !itemType || !level) continue;
    cells.push({
      lesson_node_id: lesson,
      ...(skill !== "*" ? { skill_node_id: skill } : {}),
      item_type: itemType as StudentItemType,
      difficulty_level: level as Level,
      count,
    });
  }
  return cells;
}

export function draftTotal(draft: MatrixDraft): number {
  return Object.values(draft).reduce((sum, n) => sum + (n > 0 ? Math.floor(n) : 0), 0);
}

/** Clamp a typed count to 0..min(available, 50): the UI never asks for more than the bank holds. */
export function clampCount(raw: string | number, availableCount: number): number {
  const n = typeof raw === "number" ? raw : Number.parseInt(raw, 10);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return Math.min(Math.floor(n), availableCount, MAX_CELL_QUESTIONS);
}

/**
 * A lesson-level cell and its skill-level cells draw from the same questions: their sum may not exceed what the
 * lesson holds for that (type, level). Returns the over-asked lessons so the UI can warn before generating.
 */
export function overAskedCells(draft: MatrixDraft, tree: MatrixTree | null): string[] {
  if (!tree) return [];
  const asked = new Map<string, number>();
  for (const [key, n] of Object.entries(draft)) {
    if (!(n > 0)) continue;
    const [lesson, , itemType, level] = key.split("|");
    const k = `${lesson}|${itemType}|${level}`;
    asked.set(k, (asked.get(k) ?? 0) + Math.floor(n));
  }
  const over: string[] = [];
  for (const chapter of tree.chapters) {
    for (const lesson of chapter.lessons) {
      for (const t of ITEM_TYPES) {
        for (const lv of LEVELS) {
          const want = asked.get(`${lesson.id}|${t}|${lv}`) ?? 0;
          if (want > available(lesson.counts, t, lv)) over.push(`${lesson.title} · ${ITEM_TYPE_LABEL[t]} · ${lv}`);
        }
      }
    }
  }
  return over;
}

// --- request --------------------------------------------------------------------------------------------------------

export interface DifficultyMix {
  NB: number;
  TH: number;
  VD: number;
  VDC: number;
}

export interface RandomOptions {
  singleChoice: number;
  trueFalse: number;
  shortNumeric: number;
  mix: DifficultyMix;
  lessonIds: string[];
  /** Only these "dạng" (taxonomy SKILL nodes); empty = every skill of the scope. */
  skillIds: string[];
}

export interface BuilderState {
  versionId: string;
  kind: ExamKind;
  lessonIds: string[]; // LESSON_DRILL
  cutoffId: string | null; // MIDTERM / FINAL; null = whole book
  source: "RANDOM_BY_TOPIC" | "CUSTOM_MATRIX";
  random: RandomOptions;
  matrix: MatrixDraft;
  fillPolicy: "STRICT" | "RELAXED";
  delivery: DeliveryMode;
  durationMinutes: number | null;
  seed: number | null;
}

export function buildBlueprintRequest(state: BuilderState): Record<string, unknown> {
  const base: Record<string, unknown> = {
    exam_kind: state.kind,
    source: state.source,
    curriculum_version_id: state.versionId,
    delivery: state.delivery,
    fill_policy: state.fillPolicy,
  };
  if (state.kind === "LESSON_DRILL") base.lesson_node_ids = state.lessonIds;
  else if (state.cutoffId) base.cutoff_lesson_id = state.cutoffId;
  if (state.delivery === "TIMED" && state.durationMinutes) base.duration_minutes = state.durationMinutes;
  if (state.seed !== null) base.seed = state.seed;
  if (state.source === "RANDOM_BY_TOPIC") {
    base.random = {
      single_choice_count: state.random.singleChoice,
      true_false_count: state.random.trueFalse,
      short_numeric_count: state.random.shortNumeric,
      difficulty_mix: state.random.mix,
      lesson_node_ids: state.random.lessonIds,
      ...(state.random.skillIds.length > 0 ? { skill_node_ids: state.random.skillIds } : {}),
    };
  } else {
    base.matrix = {
      source: "CUSTOM_MATRIX",
      curriculum_version_id: state.versionId,
      ...(state.kind !== "LESSON_DRILL" && state.cutoffId ? { cutoff_lesson_id: state.cutoffId } : {}),
      fill_policy: state.fillPolicy,
      cells: draftToCells(state.matrix),
    };
  }
  return base;
}

/** Why the request cannot be sent yet (Vietnamese, for the UI); null when it can. */
export function builderBlocker(state: BuilderState, tree: MatrixTree | null): string | null {
  if (!state.versionId) return "Hãy chọn môn và lớp.";
  if (state.kind === "LESSON_DRILL" && state.lessonIds.length === 0) return "Hãy chọn ít nhất một bài.";
  if (state.source === "RANDOM_BY_TOPIC") {
    const total = state.random.singleChoice + state.random.trueFalse + state.random.shortNumeric;
    if (total < 1) return "Hãy chọn số câu của đề.";
    if (total > MAX_PAPER_QUESTIONS) return `Đề tối đa ${MAX_PAPER_QUESTIONS} câu.`;
    const { NB, TH, VD, VDC } = state.random.mix;
    if (NB + TH + VD + VDC <= 0) return "Tỉ lệ mức độ cần ít nhất một mức lớn hơn 0.";
    return null;
  }
  const total = draftTotal(state.matrix);
  if (total < 1) return "Ma trận chưa có câu nào: hãy nhập số câu vào các ô.";
  if (total > MAX_PAPER_QUESTIONS) return `Đề tối đa ${MAX_PAPER_QUESTIONS} câu (đang chọn ${total}).`;
  const over = overAskedCells(state.matrix, tree);
  if (over.length > 0 && state.fillPolicy === "STRICT") return `Vượt số câu có sẵn: ${over.slice(0, 3).join("; ")}`;
  return null;
}

// --- generated paper (POST /generate, GET /practice-sessions/{id}/paper) ---------------------------------------------

export interface SanitizedOption {
  readonly display_label: string;
  readonly content_json: Record<string, unknown>;
}

export interface SanitizedQuestion {
  readonly question_version_id: string;
  readonly section_code: string;
  readonly item_type: string;
  readonly display_position: number;
  readonly stimulus_id: string | null;
  readonly stimulus_json: Record<string, unknown> | null;
  readonly stem_json: Record<string, unknown>;
  readonly options: readonly SanitizedOption[];
}

export interface CellShortage {
  readonly cell_key: string;
  readonly lesson_node_id: string | null;
  readonly skill_node_id: string | null;
  readonly item_type: string;
  readonly difficulty_level: string;
  readonly required: number;
  readonly selected: number;
  readonly available: number;
}

export interface PracticePaper {
  readonly practice_session_id: string;
  readonly status: string;
  readonly immediate_feedback: boolean;
  readonly exam_kind: ExamKind;
  readonly source: MatrixSource;
  readonly title: string;
  readonly seed: number;
  readonly questions: readonly SanitizedQuestion[];
  readonly items: readonly {
    readonly question_version_id: string;
    readonly cell_key: string;
    readonly difficulty_level: string;
    readonly lesson_node_id: string | null;
    readonly skill_node_id: string | null;
    readonly substitution_reason: string | null;
  }[];
  readonly shortfalls: readonly CellShortage[];
  readonly warnings: readonly string[];
}

export interface GenerateResponse {
  readonly delivery: DeliveryMode;
  readonly practice_session_id?: string | null;
  readonly paper?: PracticePaper | null;
  readonly assessment_id?: string | null;
  readonly attempt_id?: string | null;
  readonly duration_seconds?: number | null;
  readonly title: string;
  readonly warnings: readonly string[];
  readonly shortfalls: readonly CellShortage[];
}

/** `GET /practice-blueprints/quota`: papers the learner may still build today (Vietnam day). */
export interface PaperQuota {
  readonly used: number;
  readonly limit: number;
  readonly remaining: number;
  readonly resets_at: string;
}

export interface PreviewResponse {
  readonly seed: number;
  readonly title: string;
  readonly requested_questions: number;
  readonly selected_questions: number;
  readonly by_section: Record<string, number>;
  readonly shortfalls: readonly CellShortage[];
  readonly substitutions: number;
  readonly warnings: readonly string[];
}

export function richText(raw: unknown): string {
  if (typeof raw === "string") return raw.trim();
  if (!raw || typeof raw !== "object") return "";
  const obj = raw as Record<string, unknown>;
  for (const key of ["markdown", "stem_md", "text_md", "text", "content", "stem", "label", "body", "title"]) {
    const candidate = obj[key];
    if (typeof candidate === "string" && candidate.trim()) return candidate.trim();
  }
  return "";
}

/** A CLUSTER_TRUE_FALSE answer in the backend's canonical text (`{"a":true,...}`, keys sorted). */
export function trueFalseAnswer(sheet: Partial<Record<"a" | "b" | "c" | "d", boolean | null>>): string | null {
  const keys = ["a", "b", "c", "d"] as const;
  if (keys.some((k) => typeof sheet[k] !== "boolean")) return null;
  return JSON.stringify(Object.fromEntries(keys.map((k) => [k, sheet[k]])));
}

/** Readable form of the key the server sends back after an answer. */
export function describeExpected(itemType: string, expected: string | null | undefined): string {
  if (!expected) return "";
  if (itemType !== "CLUSTER_TRUE_FALSE") return expected;
  try {
    const parsed = JSON.parse(expected) as Record<string, boolean>;
    return Object.entries(parsed)
      .map(([k, v]) => `${k}) ${v ? "Đúng" : "Sai"}`)
      .join(" · ");
  } catch {
    return expected;
  }
}

export function problemMessage(problem: { detail?: string; title?: string } | undefined, fallback: string): string {
  return problem?.detail || problem?.title || fallback;
}
