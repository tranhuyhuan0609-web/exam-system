import Link from "next/link";
import React from "react";
import { BOOK_SERIES, bookSeriesOfCode, type BookSeriesKey } from "@/lib/public-seo-links";

/** The fields of a public curriculum version this switcher reads (a subset of `PublicCurriculumVersion`). */
export interface SwitcherVersion {
  readonly id: string;
  readonly code: string;
  readonly subject_code?: string;
  readonly grade_level?: number | string;
}

export interface BookSeriesSwitcherProps {
  versions: readonly SwitcherVersion[];
  current: SwitcherVersion;
  hrefOf: (version: SwitcherVersion) => string;
  labelOf: (version: SwitcherVersion) => string;
}

const chip = (active: boolean) =>
  `rounded-full px-3 py-1 text-xs font-bold transition ${
    active ? "bg-blue-700 text-white" : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
  }`;

function sameSubject(a: SwitcherVersion, b: SwitcherVersion): boolean {
  return String(a.subject_code ?? "").toUpperCase() === String(b.subject_code ?? "").toUpperCase();
}

/** Two rows: the grades of this subject in this series, and the three book series of this subject and grade. A series
 * that has no public version yet (its tables of contents are still checked by the editors) is shown, not linked. */
export function BookSeriesSwitcher({ versions, current, hrefOf, labelOf }: BookSeriesSwitcherProps) {
  const series = bookSeriesOfCode(current.code);
  const grades = versions
    .filter((v) => sameSubject(v, current) && bookSeriesOfCode(v.code) === series)
    .sort((a, b) => Number(a.grade_level ?? 0) - Number(b.grade_level ?? 0));
  const sameGrade = (key: BookSeriesKey) =>
    versions.find(
      (v) =>
        sameSubject(v, current) &&
        String(v.grade_level ?? "") === String(current.grade_level ?? "") &&
        bookSeriesOfCode(v.code) === key,
    );

  return (
    <div className="mt-5 space-y-2 border-t border-slate-100 pt-4" data-testid="book-series-switcher">
      <div className="flex flex-wrap items-center gap-2" aria-label="Chọn lớp">
        <span className="text-xs font-bold text-slate-500">Lớp:</span>
        {grades.map((v) => (
          <Link key={v.id} href={hrefOf(v)} className={chip(v.id === current.id)} aria-current={v.id === current.id ? "page" : undefined}>
            {labelOf(v)}
          </Link>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2" aria-label="Chọn bộ sách">
        <span className="text-xs font-bold text-slate-500">Bộ sách:</span>
        {BOOK_SERIES.map((b) => {
          const target = sameGrade(b.key);
          if (!target) {
            return (
              <span
                key={b.key}
                data-testid={`book-series-pending-${b.key}`}
                title="Mục lục bộ sách này đang được biên tập viên đối chiếu"
                className="cursor-not-allowed rounded-full border border-dashed border-slate-200 px-3 py-1 text-xs font-semibold text-slate-400"
              >
                {b.name} · đang biên tập
              </span>
            );
          }
          return (
            <Link
              key={b.key}
              href={hrefOf(target)}
              data-testid={`book-series-${b.key}`}
              className={chip(target.id === current.id)}
              aria-current={target.id === current.id ? "page" : undefined}
            >
              {b.name}
            </Link>
          );
        })}
      </div>
    </div>
  );
}
