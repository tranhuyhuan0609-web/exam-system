"use client";

import Link from "next/link";
import React, { useMemo, useState } from "react";
import { resolveMasteryIndicator, type MasteryColor } from "@/lib/workspace1-study-hub";
import type { CurriculumTreeNode } from "./types";

const MASTERY_DOT_STYLES: Record<MasteryColor, string> = {
  GREEN: "bg-emerald-500 ring-emerald-200",
  YELLOW: "bg-amber-400 ring-amber-200",
  RED: "bg-rose-500 ring-rose-200",
  GRAY: "bg-slate-400 ring-slate-200",
};

const LEVEL_BADGE_LABELS: Record<CurriculumTreeNode["level"], string> = {
  CHAPTER: "Chương",
  LESSON: "Bài",
  SECTION: "Mục",
  PROBLEM_TYPE: "Dạng bài",
};

export interface CurriculumTreeSidebarProps {
  tree: readonly CurriculumTreeNode[];
  activeNodeId: string;
  /** Called when a reader opens an item; the item itself is a real, crawlable link to /hoc-lieu/{slug}. */
  onSelectNode?: (node: CurriculumTreeNode) => void;
}

/** /hoc-lieu/{slug} of a tree item, or null for a chapter / lesson that has no published lesson yet. */
export function studyNodeHref(node: Pick<CurriculumTreeNode, "slug">): string | null {
  const slug = node.slug.trim();
  return slug ? `/hoc-lieu/${encodeURIComponent(slug)}` : null;
}

/** Does this node, or anything below it, have a published lesson? */
export function hasContent(node: CurriculumTreeNode): boolean {
  return Boolean(node.slug.trim()) || Boolean(node.children?.some(hasContent));
}

/** The ids on the way from a root to `targetId` (the active lesson): those are open by default. */
export function pathTo(tree: readonly CurriculumTreeNode[], targetId: string): string[] {
  for (const node of tree) {
    if (node.id === targetId) return [node.id];
    const below = node.children ? pathTo(node.children, targetId) : [];
    if (below.length > 0) return [node.id, ...below];
  }
  return [];
}

interface TreeBranchProps {
  node: CurriculumTreeNode;
  depth: number;
  activeNodeId: string;
  onlyWithContent: boolean;
  expanded: ReadonlySet<string>;
  onToggle: (id: string) => void;
  onSelectNode?: (node: CurriculumTreeNode) => void;
}

function TreeBranch({ node, depth, activeNodeId, onlyWithContent, expanded, onToggle, onSelectNode }: TreeBranchProps) {
  const mastery = resolveMasteryIndicator({
    masteryRatio: node.mastery.masteryRatio,
    answeredCount: node.mastery.answeredCount,
    standardError: node.mastery.standardError,
  });
  const isActive = node.id === activeNodeId;
  const href = studyNodeHref(node);
  const children = (node.children ?? []).filter((c) => !onlyWithContent || hasContent(c));
  const isOpen = expanded.has(node.id);
  const body = (
    <>
      <span
        data-testid={`mastery-dot-${node.id}`}
        data-mastery-color={mastery.color}
        data-mastery-status={mastery.status}
        title={mastery.label}
        className={`mt-1 inline-block h-2.5 w-2.5 shrink-0 rounded-full ring-2 ${MASTERY_DOT_STYLES[mastery.color]}`}
      />
      <span className="min-w-0 flex-1">
        <span className="block text-[10px] font-bold uppercase tracking-wide text-slate-400">
          {LEVEL_BADGE_LABELS[node.level]}
          {node.code ? ` · ${node.code}` : ""}
        </span>
        <span className="block leading-snug">{node.title}</span>
        {!href && <span className="mt-0.5 block text-[10px] italic text-slate-400">Chưa có nội dung</span>}
      </span>
    </>
  );

  return (
    <li data-level={node.level} data-node-id={node.id} className="space-y-1">
      <div className="flex items-start gap-1" style={{ paddingLeft: `${depth * 12}px` }}>
        {children.length > 0 ? (
          <button
            type="button"
            data-testid={`toggle-tree-node-${node.id}`}
            aria-expanded={isOpen}
            aria-label={isOpen ? `Thu gọn ${node.title}` : `Mở ${node.title}`}
            onClick={() => onToggle(node.id)}
            className="mt-1 w-4 shrink-0 text-xs text-slate-500 hover:text-slate-900"
          >
            {isOpen ? "▾" : "▸"}
          </button>
        ) : (
          <span className="w-4 shrink-0" />
        )}
        {href ? (
          <Link
            href={href}
            data-testid={`study-tree-link-${node.id}`}
            onClick={() => onSelectNode?.(node)}
            aria-current={isActive ? "page" : undefined}
            className={`flex min-w-0 flex-1 items-start gap-2 rounded-lg px-1.5 py-1.5 text-left text-xs transition ${
              isActive ? "bg-blue-50 font-semibold text-blue-900 ring-1 ring-blue-200" : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            {body}
          </Link>
        ) : (
          <div
            data-testid={`study-tree-empty-${node.id}`}
            aria-disabled="true"
            className="flex min-w-0 flex-1 items-start gap-2 rounded-lg px-1.5 py-1.5 text-left text-xs text-slate-400"
          >
            {body}
          </div>
        )}
      </div>

      {isOpen && children.length > 0 && (
        <ul className="space-y-1 border-l border-slate-200 pl-1">
          {children.map((child) => (
            <TreeBranch
              key={child.id}
              node={child}
              depth={depth + 1}
              activeNodeId={activeNodeId}
              onlyWithContent={onlyWithContent}
              expanded={expanded}
              onToggle={onToggle}
              onSelectNode={onSelectNode}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

function TreePanel({
  tree,
  activeNodeId,
  onSelectNode,
}: CurriculumTreeSidebarProps) {
  const [onlyWithContent, setOnlyWithContent] = useState(true);
  // open by default: the chapter (and lesson) of the lesson being read, or the first chapter with content
  const initial = useMemo(() => {
    const path = pathTo(tree, activeNodeId);
    if (path.length > 0) return new Set(path);
    const first = tree.find(hasContent);
    return new Set(first ? [first.id] : []);
  }, [tree, activeNodeId]);
  const [expanded, setExpanded] = useState<Set<string>>(initial);
  const roots = tree.filter((n) => !onlyWithContent || hasContent(n));
  const hidden = tree.length - roots.length;
  const toggle = (id: string) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <>
      <label className="mt-2 flex cursor-pointer items-center gap-2 text-[11px] font-semibold text-slate-600">
        <input
          type="checkbox"
          data-testid="tree-only-with-content"
          checked={onlyWithContent}
          onChange={(e) => setOnlyWithContent(e.target.checked)}
        />
        Chỉ hiện bài đã có nội dung
        {onlyWithContent && hidden > 0 && <span className="text-slate-400">(ẩn {hidden} chương)</span>}
      </label>
      <ul className="mt-3 space-y-1.5" data-testid="curriculum-tree-list">
        {roots.map((rootNode) => (
          <TreeBranch
            key={rootNode.id}
            node={rootNode}
            depth={0}
            activeNodeId={activeNodeId}
            onlyWithContent={onlyWithContent}
            expanded={expanded}
            onToggle={toggle}
            onSelectNode={onSelectNode}
          />
        ))}
      </ul>
    </>
  );
}

export function CurriculumTreeSidebar({ tree, activeNodeId, onSelectNode }: CurriculumTreeSidebarProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);

  return (
    <aside
      data-testid="workspace1-curriculum-sidebar"
      aria-label="Mục lục bài học"
      className={`shrink-0 transition-all ${collapsed ? "w-full lg:w-[56px]" : "w-full lg:w-[260px]"}`}
    >
      {/* phone / tablet (< 1024 px): the lesson comes first, the table of contents is one tap away */}
      <button
        type="button"
        data-testid="open-curriculum-drawer"
        onClick={() => setDrawerOpen(true)}
        className="flex w-full items-center justify-between rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm font-bold text-slate-800 shadow-xs lg:hidden"
      >
        <span>☰ Mục lục bài học</span>
        <span className="text-xs font-semibold text-slate-500">Chương → Bài → Dạng</span>
      </button>
      {drawerOpen && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Mục lục bài học">
          <button
            type="button"
            aria-label="Đóng mục lục"
            className="absolute inset-0 bg-slate-900/40"
            onClick={() => setDrawerOpen(false)}
          />
          <div
            data-testid="curriculum-drawer"
            className="absolute inset-y-0 left-0 w-[86%] max-w-sm overflow-y-auto bg-white p-4 shadow-xl"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-extrabold uppercase tracking-wider text-slate-800">Mục lục bài học</h2>
              <button
                type="button"
                data-testid="close-curriculum-drawer"
                onClick={() => setDrawerOpen(false)}
                className="rounded-lg border border-slate-200 px-2 py-1 text-xs font-bold"
              >
                Đóng
              </button>
            </div>
            <TreePanel key={activeNodeId} tree={tree} activeNodeId={activeNodeId} onSelectNode={(n) => { setDrawerOpen(false); onSelectNode?.(n); }} />
          </div>
        </div>
      )}

      {/* desktop: the sticky panel beside the lesson */}
      <div className="sticky top-[76px] hidden rounded-2xl border border-slate-200 bg-white p-3 shadow-xs lg:block" data-testid="curriculum-desktop-panel">
        <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-2">
          {!collapsed && (
            <div>
              <h2 className="text-xs font-extrabold uppercase tracking-wider text-slate-800">Mục lục bài học</h2>
              <p className="text-[11px] text-slate-500">Chương → Bài → Dạng bài</p>
            </div>
          )}
          <button
            type="button"
            data-testid="toggle-curriculum-sidebar"
            onClick={() => setCollapsed((prev) => !prev)}
            aria-expanded={!collapsed}
            aria-label={collapsed ? "Mở rộng mục lục" : "Thu gọn mục lục"}
            className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
          >
            {collapsed ? ">>" : "<<"}
          </button>
        </div>
        {!collapsed && <TreePanel key={activeNodeId} tree={tree} activeNodeId={activeNodeId} onSelectNode={onSelectNode} />}
      </div>
    </aside>
  );
}
