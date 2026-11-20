"use client";

import React from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { QuestionFigures } from "@/components/exam-room/QuestionFigures";
import type { ExamFigure } from "@/components/exam-room/types";
import {
  normalizeQuestionOption,
  normalizeQuestionStem,
  normalizeQuestionText,
} from "@/lib/question-normalize";
import { SafeKatexText } from "./SafeKatexText";

export type QuestionContentKind = "stem" | "option" | "explanation";

export interface QuestionContentProps {
  /** Raw markdown / LaTeX / prose content for a question stem, option, or explanation. */
  readonly text: string;
  /** Optional `ExamFigure[]`, `stem_json.media` array, or `stem_json` object carrying `media`. */
  readonly media?: unknown;
  readonly kind?: QuestionContentKind;
  readonly displayMode?: boolean;
  readonly pureFormula?: boolean;
  readonly className?: string;
}

export function resolveMediaFigures(media: unknown): readonly ExamFigure[] {
  if (!media) return [];
  const rawList = Array.isArray(media)
    ? media
    : typeof media === "object" && Array.isArray((media as Record<string, unknown>).media)
      ? ((media as Record<string, unknown>).media as unknown[])
      : [];

  const figures: ExamFigure[] = [];
  for (const entry of rawList) {
    if (!entry || typeof entry !== "object") continue;
    const item = entry as Record<string, unknown>;
    if (typeof item.assetId === "string" && item.assetId) {
      const alt =
        typeof item.alt === "string" && item.alt ? item.alt : `Hình ${figures.length + 1}`;
      figures.push({ assetId: item.assetId, alt });
      continue;
    }
    if (item.type === "image" && typeof item.asset_id === "string" && item.asset_id) {
      const alt =
        typeof item.alt === "string" && item.alt ? item.alt : `Hình ${figures.length + 1}`;
      figures.push({ assetId: item.asset_id, alt });
    }
  }
  return figures;
}

const MATH_TOKEN_PATTERN = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$)/g;
const PLACEHOLDER_PREFIX = "\uE000H2M";
const PLACEHOLDER_SUFFIX = "\uE001";
const PLACEHOLDER_SPLIT_PATTERN = /(\uE000H2M\d+\uE001)/g;
const PLACEHOLDER_EXACT_PATTERN = /^\uE000H2M(\d+)\uE001$/;

function extractMathPlaceholders(source: string): {
  readonly masked: string;
  readonly tokens: readonly string[];
} {
  const tokens: string[] = [];
  const masked = source.replace(MATH_TOKEN_PATTERN, (match) => {
    const idx = tokens.length;
    tokens.push(match);
    return `${PLACEHOLDER_PREFIX}${idx}${PLACEHOLDER_SUFFIX}`;
  });
  return { masked, tokens };
}

function restoreMathInString(value: string, tokens: readonly string[]): React.ReactNode {
  if (!value.includes(PLACEHOLDER_PREFIX)) {
    return value;
  }
  const parts = value.split(PLACEHOLDER_SPLIT_PATTERN);
  return parts.map((part, idx) => {
    const match = PLACEHOLDER_EXACT_PATTERN.exec(part);
    if (!match) {
      return part;
    }
    const tokenIndex = Number(match[1]);
    const originalMath = tokens[tokenIndex];
    if (originalMath === undefined) {
      return part;
    }
    return <SafeKatexText key={`math-${idx}-${tokenIndex}`} text={originalMath} />;
  });
}

function restoreMathInChildren(children: React.ReactNode, tokens: readonly string[]): React.ReactNode {
  return React.Children.map(children, (child) => {
    if (typeof child === "string") {
      return restoreMathInString(child, tokens);
    }
    if (React.isValidElement<{ children?: React.ReactNode }>(child) && child.props.children !== undefined) {
      return React.cloneElement(child, {
        ...child.props,
        children: restoreMathInChildren(child.props.children, tokens),
      });
    }
    return child;
  });
}

function buildMarkdownComponents(tokens: readonly string[]): Components {
  const renderChildren = (children: React.ReactNode) => restoreMathInChildren(children, tokens);

  return {
    h1: ({ children }) => <h1 className="my-2 text-lg font-bold">{renderChildren(children)}</h1>,
    h2: ({ children }) => <h2 className="my-2 text-base font-bold">{renderChildren(children)}</h2>,
    h3: ({ children }) => <h3 className="my-1.5 text-sm font-bold">{renderChildren(children)}</h3>,
    h4: ({ children }) => <h4 className="my-1 text-sm font-semibold">{renderChildren(children)}</h4>,
    p: ({ children }) => (
      <p className="my-1.5 whitespace-pre-line leading-relaxed first:mt-0 last:mb-0">
        {renderChildren(children)}
      </p>
    ),
    strong: ({ children }) => <strong className="font-bold">{renderChildren(children)}</strong>,
    em: ({ children }) => <em className="italic">{renderChildren(children)}</em>,
    ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-5">{renderChildren(children)}</ul>,
    ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-5">{renderChildren(children)}</ol>,
    li: ({ children }) => <li className="leading-relaxed">{renderChildren(children)}</li>,
    blockquote: ({ children }) => (
      <blockquote className="my-2 border-l-4 border-slate-300 pl-3 text-slate-700 italic">
        {renderChildren(children)}
      </blockquote>
    ),
    table: ({ children }) => (
      <div
        data-testid="question-markdown-table-wrap"
        className="my-3 w-full max-w-full overflow-x-auto rounded-lg border border-slate-300 bg-white"
      >
        <table className="w-full min-w-max border-collapse text-sm text-slate-900">
          {children}
        </table>
      </div>
    ),
    thead: ({ children }) => (
      <thead className="bg-slate-100 text-xs font-bold text-slate-800">{children}</thead>
    ),
    tbody: ({ children }) => <tbody className="divide-y divide-slate-200">{children}</tbody>,
    tr: ({ children }) => <tr className="even:bg-slate-50/60">{children}</tr>,
    th: ({ children, style }) => (
      <th
        style={style}
        className="border border-slate-300 px-3 py-2 font-bold text-slate-900"
      >
        {renderChildren(children)}
      </th>
    ),
    td: ({ children, style }) => (
      <td
        style={style}
        className="border border-slate-300 px-3 py-2 text-slate-800"
      >
        {renderChildren(children)}
      </td>
    ),
    a: ({ href, children }) => (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="text-blue-700 underline hover:text-blue-900"
      >
        {renderChildren(children)}
      </a>
    ),
    code: ({ children }) => (
      <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-xs text-slate-800">
        {children}
      </code>
    ),
  };
}

/**
 * Single shared question-content renderer used across Exam Room, Question Bank,
 * Studio Authoring/Review/Similar previews, and Result/Explanation views.
 * Supports GFM Markdown tables (horizontal scroll on mobile + borders) alongside safe KaTeX math.
 */
export function QuestionContent({
  text,
  media,
  kind = "stem",
  displayMode = false,
  pureFormula = false,
  className = "",
}: QuestionContentProps) {
  if (pureFormula) {
    return (
      <span data-question-content={kind} className={className}>
        <SafeKatexText
          text={normalizeQuestionText(text)}
          displayMode={displayMode}
          pureFormula
        />
      </span>
    );
  }

  if (kind === "option") {
    return (
      <span data-question-content={kind} className={className}>
        <SafeKatexText
          text={normalizeQuestionOption(text)}
          displayMode={displayMode}
        />
      </span>
    );
  }

  const normalizedStem = normalizeQuestionStem(text);
  const { masked, tokens } = extractMathPlaceholders(normalizedStem);
  const components = buildMarkdownComponents(tokens);
  const figures = resolveMediaFigures(media);

  return (
    <div data-question-content={kind} className={className}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {masked}
      </ReactMarkdown>
      {figures.length > 0 && <QuestionFigures figures={figures} />}
    </div>
  );
}
