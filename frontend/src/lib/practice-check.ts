/**
 * The inline check of a public practice question under a lesson (client-safe, pure): the same rules as the
 * server's deterministic scoring (`app/modules/grading/internal/scoring.py`), so "Đúng" here is "Đúng" in an exam.
 *  - SHORT_NUMERIC: the THPTQG input rules (`validateShortNumericInput`: at most 4 characters, comma or dot, no
 *    thousands separator) and |answer - key| <= 0.01 (the default `NumericParsePolicy.tolerance`).
 *  - CLUSTER_TRUE_FALSE: all four statements answered (`evaluateClusterTrueFalseState`), then the THPTQG 2025 scale
 *    for 0..4 matches (0, 0.1, 0.25, 0.5, 1 of the item's points).
 */

import {
  evaluateClusterTrueFalseState,
  validateShortNumericInput,
  type ClusterTrueFalseAnswers,
} from "@/lib/exam-input-policy";

export const SHORT_NUMERIC_TOLERANCE = 0.01;
export const TF_KEYS = ["a", "b", "c", "d"] as const;
export type TfKey = (typeof TF_KEYS)[number];
/** Share of the item's points for 0..4 matching statements (server `TF4_SCORING_MAP`). */
export const TF4_SCALE: readonly number[] = [0, 0.1, 0.25, 0.5, 1];

export type ShortNumericCheck =
  | { readonly status: "INVALID"; readonly warning: string }
  | { readonly status: "CHECKED"; readonly correct: boolean; readonly value: number };

/** Check a short-numeric answer against the key (`"0.5"`, `"-2"`; a comma key is read too). */
export function checkShortNumeric(raw: string, key: string, tolerance = SHORT_NUMERIC_TOLERANCE): ShortNumericCheck {
  const input = validateShortNumericInput(raw);
  if (!input.valid || input.normalizedValue === null) {
    return { status: "INVALID", warning: input.warning ?? "Hãy nhập một số (tối đa 4 ký tự)." };
  }
  const value = Number(input.normalizedValue);
  const target = Number(String(key).trim().replace(",", "."));
  if (!Number.isFinite(value) || !Number.isFinite(target)) {
    return { status: "INVALID", warning: "Giá trị số chưa hợp lệ." };
  }
  // a tiny epsilon: 0.1 + 0.2 style float error must not turn a right answer wrong
  return { status: "CHECKED", correct: Math.abs(value - target) <= tolerance + 1e-9, value };
}

export type ClusterTrueFalseCheck =
  | { readonly status: "INCOMPLETE"; readonly answered: number }
  | {
      readonly status: "CHECKED";
      readonly matched: number;
      readonly share: number;
      readonly perStatement: Readonly<Record<TfKey, boolean>>;
    };

/** Check the four Đúng/Sai answers against the key. Fewer than four answered: nothing is graded yet. */
export function checkClusterTrueFalse(
  answers: ClusterTrueFalseAnswers,
  key: Readonly<Partial<Record<TfKey, boolean>>>,
): ClusterTrueFalseCheck {
  if (evaluateClusterTrueFalseState(answers) !== "COMPLETE") {
    return { status: "INCOMPLETE", answered: TF_KEYS.filter((k) => typeof answers[k] === "boolean").length };
  }
  const perStatement = Object.fromEntries(TF_KEYS.map((k) => [k, answers[k] === key[k]])) as Record<TfKey, boolean>;
  const matched = TF_KEYS.filter((k) => perStatement[k]).length;
  return { status: "CHECKED", matched, share: TF4_SCALE[matched] ?? 0, perStatement };
}
