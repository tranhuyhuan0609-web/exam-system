import type { StudioBlockInput, StudioBlockType } from "@/lib/block-studio-linter";
import type { TaxonomyNodeLike, TaxonomyTree } from "@/lib/taxonomy-tree";

/** One block as the API stores it (`content_versions.blocks_json`). */
export interface ContentBlockJson {
  readonly block_order: number;
  readonly block_type: string;
  readonly payload_json: Readonly<Record<string, unknown>>;
}

export interface ContentItemJson {
  readonly id: string;
  readonly tenant_id: string;
  readonly visibility_scope: string;
  readonly content_type: string;
  readonly slug: string;
  readonly curriculum_node_id: string | null;
  readonly primary_taxonomy_node_id: string | null;
  readonly current_version_id: string | null;
  readonly acquisition_status: string;
  readonly verification_status: string;
  readonly rights_status: string;
  readonly publication_status: string;
  readonly access_tier: string;
  readonly created_at: string;
}

export interface ContentBankListItem {
  readonly item: ContentItemJson;
  readonly taxonomy_code_path: string | null;
  readonly version_id: string;
  readonly version_no: number;
  readonly title: string;
  readonly summary_md: string | null;
  readonly status: string;
  readonly is_immutable: boolean;
  readonly block_count: number;
  readonly blocks_preview: readonly {
    readonly block_order: number;
    readonly block_type: string;
    readonly heading?: string;
    readonly text?: string;
    readonly solution_md?: string;
  }[];
}

export interface ContentBankListResponse {
  readonly items: readonly ContentBankListItem[];
  readonly next_cursor: string | null;
  readonly has_more: boolean;
  readonly limit: number;
}

export interface ContentVersionJson {
  readonly id: string;
  readonly content_item_id: string;
  readonly version_no: number;
  readonly title: string;
  readonly summary_md: string | null;
  readonly blocks: readonly ContentBlockJson[];
  readonly status: string;
  readonly is_immutable: boolean;
  readonly created_at: string;
}

export interface ContentBankDetail {
  readonly item: ContentItemJson;
  readonly taxonomy_code_path: string | null;
  readonly shown_version: ContentVersionJson;
  readonly versions: readonly {
    readonly id: string;
    readonly version_no: number;
    readonly title: string;
    readonly status: string;
    readonly is_immutable: boolean;
    readonly created_at: string;
  }[];
  readonly can_edit: boolean;
}

export interface ContentTopicCount {
  readonly taxonomy_node_id: string | null;
  readonly code_path: string | null;
  readonly content_type: string;
  readonly publication_status: string;
  readonly available: number;
}

export interface ContentBankFilters {
  readonly q: string;
  readonly contentType: string;
  readonly publicationStatus: string;
  readonly verificationStatus: string;
  readonly taxonomyNodeId: string;
}

export const CONTENT_TYPE_LABELS: Readonly<Record<string, string>> = {
  LESSON: "Bài giảng / Phương pháp giải",
  DOCUMENT: "Tài liệu chuyên đề",
  ARTICLE: "Bài viết",
  VIDEO: "Video",
  FLASHCARD_SET: "Bộ flashcard",
  VOCABULARY_SET: "Bộ từ vựng",
};

export const BLOCK_LABELS: Readonly<Record<string, { readonly label: string; readonly accent: string }>> = {
  THEORY_SUMMARY: { label: "Tóm tắt lý thuyết", accent: "border-l-blue-600 bg-blue-50/70 text-blue-900" },
  FORMULA_BOX: { label: "Hộp công thức", accent: "border-l-indigo-600 bg-indigo-50/80 text-indigo-900" },
  METHOD_STEPS: { label: "Phương pháp giải", accent: "border-l-emerald-600 bg-emerald-50/70 text-emerald-900" },
  TIP_WARNING: { label: "Lưu ý / Mẹo", accent: "border-l-amber-500 bg-amber-50/80 text-amber-900" },
  WORKED_EXAMPLE: { label: "Ví dụ minh họa + Lời giải", accent: "border-l-slate-700 bg-slate-100/80 text-slate-900" },
  INTERACTIVE_QUESTION_EMBED: { label: "Câu hỏi tương tác", accent: "border-l-purple-600 bg-purple-50/70 text-purple-900" },
  HTML_TABLE: { label: "Bảng dữ liệu", accent: "border-l-cyan-600 bg-cyan-50/70 text-cyan-900" },
};

const STUDIO_BLOCK_TYPES: ReadonlySet<string> = new Set(Object.keys(BLOCK_LABELS));

export function blockLabel(blockType: string): { readonly label: string; readonly accent: string } {
  return BLOCK_LABELS[blockType] ?? { label: blockType, accent: "border-l-slate-400 bg-slate-50 text-slate-800" };
}

/** The readable text of a block, whatever key its author used (`text`, `latex` of a formula box, `markdown`). */
export function blockText(payload: Readonly<Record<string, unknown>>): string {
  for (const key of ["text", "latex", "markdown", "md"]) {
    const value = payload[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return "";
}

export function blockSolution(payload: Readonly<Record<string, unknown>>): string {
  for (const key of ["solution_md", "solution"]) {
    const value = payload[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return "";
}

export function buildContentBankUrl(filters: ContentBankFilters, cursor?: string | null, limit = 30): string {
  const params = new URLSearchParams();
  params.set("limit", String(limit));
  if (filters.q.trim()) params.set("q", filters.q.trim());
  if (filters.contentType) params.set("content_type", filters.contentType);
  if (filters.publicationStatus) params.set("publication_status", filters.publicationStatus);
  if (filters.verificationStatus) params.set("verification_status", filters.verificationStatus);
  if (filters.taxonomyNodeId) params.set("primary_taxonomy_node_id", filters.taxonomyNodeId);
  if (cursor) params.set("cursor", cursor);
  return `/api/v1/content?${params.toString()}`;
}

/** How many items each node holds with everything under it: a count on `...c1.b2.d3` adds to `d3`, `b2`, `c1`, ... */
export function countsBySubtree(
  counts: readonly ContentTopicCount[],
  tree: TaxonomyTree,
  contentType = "",
): ReadonlyMap<string, number> {
  const out = new Map<string, number>();
  for (const c of counts) {
    if (contentType && c.content_type !== contentType) continue;
    const path = c.code_path ?? (c.taxonomy_node_id ? tree.byId.get(c.taxonomy_node_id)?.code_path : undefined);
    if (!path) continue;
    const parts = path.split(".");
    for (let cut = parts.length; cut >= 1; cut -= 1) {
      const node = tree.byCodePath.get(parts.slice(0, cut).join("."));
      if (node) out.set(node.id, (out.get(node.id) ?? 0) + c.available);
    }
  }
  return out;
}

export interface StatsRow {
  readonly node: TaxonomyNodeLike;
  readonly count: number;
}

/** The rows of the statistics table under the selected node (its children), or the subjects when none is chosen. */
export function statsRows(
  tree: TaxonomyTree,
  bySubtree: ReadonlyMap<string, number>,
  selectedNodeId: string,
): readonly StatsRow[] {
  const nodes = selectedNodeId ? (tree.childrenByParentId.get(selectedNodeId) ?? []) : tree.gradeRoots;
  return nodes.map((node) => ({ node, count: bySubtree.get(node.id) ?? 0 }));
}

/** The level a statistics row stands for, as the table heads it (Môn > Chương > Bài > Dạng). */
export function levelLabel(depth: number): string {
  return ["Môn / Khối", "Chương", "Bài", "Dạng"][depth] ?? "Mục con";
}

/** A stored block as the Block Studio edits it (its text in `markdown`, a worked example with its solution). */
export function toStudioBlock(block: ContentBlockJson): StudioBlockInput {
  const blockType = (STUDIO_BLOCK_TYPES.has(block.block_type) ? block.block_type : "THEORY_SUMMARY") as StudioBlockType;
  const text = blockText(block.payload_json);
  const solution = blockSolution(block.payload_json);
  const assets = block.payload_json.asset_ids;
  return {
    blockOrder: block.block_order,
    blockType,
    markdown: solution ? `${text}\n\nLời giải:\n${solution}` : text,
    ...(Array.isArray(assets) ? { assetIds: assets.filter((a): a is string => typeof a === "string") } : {}),
  };
}

/** The payload to save for an edited block, keeping the keys the author did not touch (heading, source, assets). */
export function editedBlockPayload(
  original: ContentBlockJson,
  text: string,
  solution?: string,
): Record<string, unknown> {
  const payload: Record<string, unknown> = { ...original.payload_json };
  const key = typeof payload.text === "string" || original.block_type !== "FORMULA_BOX" ? "text" : "latex";
  payload[key] = text;
  if (solution !== undefined) {
    if (solution.trim()) payload.solution_md = solution;
    else delete payload.solution_md;
  }
  return payload;
}
