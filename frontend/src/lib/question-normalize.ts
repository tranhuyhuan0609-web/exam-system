const WRAPPED_LITERAL_SUBITEM_PATTERN = /\$\s*\\n([a-kA-K1-9])\s*\$(?=[.)])/g;
const LITERAL_CRLF_PATTERN = /\\r\\n(?=[a-kA-K1-9][.)]|(?![a-z]))/g;
const LITERAL_NEWLINE_PATTERN = /\\n(?=[a-kA-K1-9][.)]|(?![a-z]))/g;
const FIGURE_TAG_PATTERN = /([ \t]*)\[\[FIG_P\d+_\d+\]\]([ \t]*)/g;
const EXCESS_BLANK_LINES_PATTERN = /\n{3,}/g;
const MATH_DELIMITER_PATTERN = /(?<!\\)\$|\\\(|\\\[/;
const LATEX_COMMAND_PATTERN = /\\[a-zA-Z]{2,}/;

const MATH_TOKEN_SPLIT_PATTERN = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$)/g;
const EXACT_MATH_TOKEN_PATTERN = /^(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$)$/;

function normalizeProseSegment(segment: string): string {
  return segment
    .replace(/\btích Đ\s+Cartesian\b/g, "tích Đề-các (Cartesian)")
    .replace(/([.!?:\n])\s*(#{2,4}\s+)/g, "$1\n\n$2")
    .replace(/([.!?])\s+-\s+(?=[A-ZÀ-ỸĐ0-9$*\\(])/g, "$1\n- ")
    .replace(/:\s+-\s+(?=[A-ZÀ-ỸĐ0-9$*\\(])/g, ":\n- ")
    .replace(/^\s*-\s+/gm, "- ");
}

/**
 * Normalizes legacy/escaped question content before Markdown/KaTeX rendering:
 * 1. Converts literal two-character `\n` (and `\r\n`) into real newlines, WITHOUT touching
 *    LaTeX commands such as `\neq`, `\nu`, `\nabla`, `\ne`, `\neg`, `\notin`, etc.
 * 2. Strips legacy inline figure markers like `[[FIG_P1_0]]` cleanly.
 * 3. Expands inline `###` headings and inline `- ` bullets outside math delimiters so Markdown renders lists.
 */
export function normalizeQuestionText(raw: string): string {
  if (!raw) return "";

  const base = raw
    .replace(/\\"/g, '"')
    .replace(WRAPPED_LITERAL_SUBITEM_PATTERN, "\n$1")
    .replace(LITERAL_CRLF_PATTERN, "\n")
    .replace(LITERAL_NEWLINE_PATTERN, "\n")
    .replace(FIGURE_TAG_PATTERN, (_match, before: string, after: string) =>
      before.length > 0 && after.length > 0 ? " " : "",
    );

  const rebuilt = base
    .split(MATH_TOKEN_SPLIT_PATTERN)
    .map((part) => (EXACT_MATH_TOKEN_PATTERN.test(part) ? part : normalizeProseSegment(part)))
    .join("");

  return rebuilt.replace(EXCESS_BLANK_LINES_PATTERN, "\n\n").trim();
}

/**
 * Normalizes a question stem or explanation before Markdown + KaTeX rendering.
 */
export function normalizeQuestionStem(raw: string): string {
  return normalizeQuestionText(raw);
}

/**
 * Normalizes an answer option before KaTeX rendering.
 * If the option contains raw LaTeX commands (`\int`, `\frac`, `\pi`, `\infty`, `\sqrt`, ...)
 * without any math delimiter (`$`, `\(`, `\[`), wraps the entire option in `$...$`.
 */
export function normalizeQuestionOption(raw: string): string {
  const normalized = normalizeQuestionText(raw);
  if (!normalized) return "";

  if (MATH_DELIMITER_PATTERN.test(normalized)) {
    return normalized;
  }

  if (LATEX_COMMAND_PATTERN.test(normalized)) {
    return `$${normalized}$`;
  }

  return normalized;
}
