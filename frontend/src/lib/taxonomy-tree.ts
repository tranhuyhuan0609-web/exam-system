export interface TaxonomyNodeLike {
  readonly id: string;
  readonly code: string;
  readonly name: string;
  readonly node_type: string;
  readonly code_path: string;
  readonly parent_id?: string | null;
}

export interface TaxonomyTree {
  readonly scopedNodes: readonly TaxonomyNodeLike[];
  readonly byId: ReadonlyMap<string, TaxonomyNodeLike>;
  readonly byCodePath: ReadonlyMap<string, TaxonomyNodeLike>;
  readonly gradeRoots: readonly TaxonomyNodeLike[];
  readonly childrenByParentId: ReadonlyMap<string, readonly TaxonomyNodeLike[]>;
}

const SEGMENT_NUM_RE = /^([A-Za-z_]+?)(\d+)$/;

function compareSegments(a: string, b: string): number {
  const ma = SEGMENT_NUM_RE.exec(a);
  const mb = SEGMENT_NUM_RE.exec(b);
  if (ma && mb && ma[1] === mb[1]) {
    return Number(ma[2]) - Number(mb[2]);
  }
  return a.localeCompare(b, "vi");
}

/** Natural curriculum order: `c1, c2, ..., c10`, `b1, b2, ..., b10`, `d1, d2, ...`. */
export function compareTaxonomyNodes(a: TaxonomyNodeLike, b: TaxonomyNodeLike): number {
  const pa = a.code_path.split(".");
  const pb = b.code_path.split(".");
  const len = Math.min(pa.length, pb.length);
  for (let i = 0; i < len; i += 1) {
    const cmp = compareSegments(pa[i]!, pb[i]!);
    if (cmp !== 0) return cmp;
  }
  if (pa.length !== pb.length) return pa.length - pb.length;
  return a.name.localeCompare(b.name, "vi");
}

function resolveParentId(
  node: TaxonomyNodeLike,
  scopedById: ReadonlyMap<string, TaxonomyNodeLike>,
  scopedByCodePath: ReadonlyMap<string, TaxonomyNodeLike>,
): string | null {
  if (node.parent_id && scopedById.has(node.parent_id)) {
    return node.parent_id;
  }
  const parts = node.code_path.split(".");
  for (let cut = parts.length - 1; cut >= 1; cut -= 1) {
    const ancestor = scopedByCodePath.get(parts.slice(0, cut).join("."));
    if (ancestor && ancestor.id !== node.id) {
      return ancestor.id;
    }
  }
  return null;
}

/**
 * Builds a clean parent-child taxonomy tree. When K12 curriculum nodes (`k12.*`) are present,
 * filters the selector tree to K12 roots starting at Grade/Subject level (e.g. `Toán 10` ->
 * `Chương 1` -> `Bài 1` -> `Dạng 1`), while still indexing all nodes in `byId` for lookup.
 */
export function buildTaxonomyTree(nodes: readonly TaxonomyNodeLike[]): TaxonomyTree {
  const byId = new Map<string, TaxonomyNodeLike>();
  const byCodePath = new Map<string, TaxonomyNodeLike>();
  for (const n of nodes) {
    byId.set(n.id, n);
    byCodePath.set(n.code_path, n);
  }

  const hasK12 = nodes.some((n) => n.code_path.startsWith("k12."));
  const scopedNodes = (
    hasK12
      ? nodes.filter((n) => n.code_path.startsWith("k12.") && n.code_path.split(".").length >= 3)
      : [...nodes]
  ).sort(compareTaxonomyNodes);

  const scopedById = new Map<string, TaxonomyNodeLike>();
  const scopedByCodePath = new Map<string, TaxonomyNodeLike>();
  for (const n of scopedNodes) {
    scopedById.set(n.id, n);
    scopedByCodePath.set(n.code_path, n);
  }

  const childrenMap = new Map<string, TaxonomyNodeLike[]>();
  const roots: TaxonomyNodeLike[] = [];
  for (const n of scopedNodes) {
    const pid = resolveParentId(n, scopedById, scopedByCodePath);
    if (pid) {
      const bucket = childrenMap.get(pid);
      if (bucket) {
        bucket.push(n);
      } else {
        childrenMap.set(pid, [n]);
      }
    } else {
      roots.push(n);
    }
  }

  for (const bucket of childrenMap.values()) {
    bucket.sort(compareTaxonomyNodes);
  }
  roots.sort(compareTaxonomyNodes);

  return {
    scopedNodes,
    byId,
    byCodePath,
    gradeRoots: roots,
    childrenByParentId: childrenMap,
  };
}

/**
 * Returns the ordered ancestor chain from the Grade/Root level down to `nodeId`
 * (e.g. `[Toán 10, Chương 1, Bài 1, Dạng 1]`).
 */
export function getTaxonomyTrail(nodeId: string, tree: TaxonomyTree): readonly TaxonomyNodeLike[] {
  const target = tree.byId.get(nodeId);
  if (!target) return [];

  const isK12 = target.code_path.startsWith("k12.");
  const minSegments = isK12 ? 3 : 1;

  const chain: TaxonomyNodeLike[] = [];
  const seen = new Set<string>();
  let cursor: TaxonomyNodeLike | undefined = target;
  while (cursor && !seen.has(cursor.id)) {
    seen.add(cursor.id);
    if (cursor.code_path.split(".").length >= minSegments) {
      chain.push(cursor);
    }
    const pid = resolveParentId(cursor, tree.byId, tree.byCodePath);
    cursor = pid ? tree.byId.get(pid) : undefined;
  }
  chain.reverse();

  // Fallback to code_path prefix chain if parent_id wasn't linked in a partial dataset.
  if (chain.length <= 1 && target.code_path.includes(".")) {
    const parts = target.code_path.split(".");
    const prefixChain: TaxonomyNodeLike[] = [];
    for (let cut = minSegments; cut <= parts.length; cut += 1) {
      const node = tree.byCodePath.get(parts.slice(0, cut).join("."));
      if (node) prefixChain.push(node);
    }
    if (prefixChain.length > chain.length) {
      return prefixChain;
    }
  }

  return chain;
}

export interface GradeLevelOption {
  readonly key: string;
  readonly label: string;
}

export interface CascadingTaxonomySelection {
  readonly gradeKey: string;
  readonly gradeId: string;
  readonly chapterId: string;
  readonly lessonId: string;
  readonly skillId: string;
  readonly gradeLevelOptions: readonly GradeLevelOption[];
  readonly gradeOptions: readonly TaxonomyNodeLike[];
  readonly chapterOptions: readonly TaxonomyNodeLike[];
  readonly lessonOptions: readonly TaxonomyNodeLike[];
  readonly skillOptions: readonly TaxonomyNodeLike[];
}

const GRADE_PATH_RE = /_(\d{1,2})(?:$|\.)/;
const GRADE_NAME_RE = /\b(\d{1,2})\b\s*$/;

export function extractGradeLevel(node: TaxonomyNodeLike): GradeLevelOption {
  const pathMatch = GRADE_PATH_RE.exec(node.code_path) ?? GRADE_PATH_RE.exec(node.code);
  if (pathMatch?.[1]) {
    return { key: pathMatch[1], label: `Lớp ${pathMatch[1]}` };
  }
  const nameMatch = GRADE_NAME_RE.exec(node.name.trim());
  if (nameMatch?.[1]) {
    return { key: nameMatch[1], label: `Lớp ${nameMatch[1]}` };
  }
  return { key: "other", label: "Khác" };
}

export function getCascadingTaxonomySelection(
  selectedNodeId: string,
  tree: TaxonomyTree,
  selectedGradeKey = "",
): CascadingTaxonomySelection {
  const trail = selectedNodeId ? getTaxonomyTrail(selectedNodeId, tree) : [];
  const gradeId = trail[0]?.id ?? "";
  const chapterId = trail[1]?.id ?? "";
  const lessonId = trail[2]?.id ?? "";
  const skillId = trail[3]?.id ?? "";

  const gradeBuckets = new Map<string, GradeLevelOption>();
  for (const root of tree.gradeRoots) {
    const g = extractGradeLevel(root);
    if (!gradeBuckets.has(g.key)) {
      gradeBuckets.set(g.key, g);
    }
  }
  const gradeLevelOptions = Array.from(gradeBuckets.values()).sort((a, b) => {
    const na = Number(a.key);
    const nb = Number(b.key);
    if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
    if (Number.isFinite(na)) return -1;
    if (Number.isFinite(nb)) return 1;
    return a.label.localeCompare(b.label, "vi");
  });

  const inferredGradeKey = trail[0] ? extractGradeLevel(trail[0]).key : "";
  const gradeKey = inferredGradeKey || selectedGradeKey;
  const gradeOptions = gradeKey
    ? tree.gradeRoots.filter((root) => extractGradeLevel(root).key === gradeKey)
    : [];

  return {
    gradeKey,
    gradeId,
    chapterId,
    lessonId,
    skillId,
    gradeLevelOptions,
    gradeOptions,
    chapterOptions: gradeId ? (tree.childrenByParentId.get(gradeId) ?? []) : [],
    lessonOptions: chapterId ? (tree.childrenByParentId.get(chapterId) ?? []) : [],
    skillOptions: lessonId ? (tree.childrenByParentId.get(lessonId) ?? []) : [],
  };
}
