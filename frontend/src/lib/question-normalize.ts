const WRAPPED_LITERAL_SUBITEM_PATTERN = /\$\s*\\n([a-kA-K1-9])\s*\$(?=[.)])/g;
const LITERAL_CRLF_PATTERN = /\\r\\n(?=[a-kA-K1-9][.)]|(?![a-z]))/g;
const LITERAL_NEWLINE_PATTERN = /\\n(?=[a-kA-K1-9][.)]|(?![a-z]))/g;
const FIGURE_TAG_PATTERN = /([ \t]*)\[\[FIG_P\d+_\d+\]\]([ \t]*)/g;
const EXCESS_BLANK_LINES_PATTERN = /\n{3,}/g;
const MATH_DELIMITER_PATTERN = /(?<!\\)\$|\\\(|\\\[/;
const LATEX_COMMAND_PATTERN = /\\[a-zA-Z]{2,}/;

/**
 * Normalizes legacy/escaped question content before Markdown/KaTeX rendering:
 * 1. Converts literal two-character `\n` (and `\r\n`) into real newlines, WITHOUT touching
 *    LaTeX commands such as `\neq`, `\nu`, `\nabla`, `\ne`, `\neg`, `\notin`, etc.
 * 2. Strips legacy inline figure markers like `[[FIG_P1_0]]` cleanly.
 */
export function normalizeQuestionText(raw: string): string {
  if (!raw) return "";

  return raw
    .replace(/\\"/g, '"')
    .replace(WRAPPED_LITERAL_SUBITEM_PATTERN, "\n$1")
    .replace(LITERAL_CRLF_PATTERN, "\n")
    .replace(LITERAL_NEWLINE_PATTERN, "\n")
    .replace(FIGURE_TAG_PATTERN, (_match, before: string, after: string) =>
      before.length > 0 && after.length > 0 ? " " : "",
    )
    .replace(/([.!?:\n])\s*(#{2,4}\s+)/g, "$1\n\n$2")
    .replace(EXCESS_BLANK_LINES_PATTERN, "\n\n")
    .trim();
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
