"""Weekly quality report of the Drive exam-bank harvest (read-only).

Run it before deciding on a paid bulk run:

    python scripts/drive_ingest_report.py                 # last 7 days, tenant h2edu-demo
    python scripts/drive_ingest_report.py --days 30 --json-out logs/drive_report.json

Per exam root (EXAM25_MATH, …) it reports the papers ingested, how many questions were extracted vs. stored (the rest
are unresolved, mostly AI quota), the questions' publication / verification status, why the Flow 3 gate held some
back (`question.quarantined` / `question.review.required` reason codes), the catalogue names that look wrong, the
third-party marks left in stored text, and a pace estimate for the rest of the Drive plan.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# A name whose organizer is a bare code (`Trường THPT Hh3`) or whose title kept file noise.
SUSPICIOUS_TITLE = re.compile(
    r"–\s*(?:Trường THPT\s+)?[A-Za-zĐđ]{1,3}\d*\b(?!\s*\w)|[\[\]_@]|\b(?:docx?|pdf|hdg|tiktok)\b", re.IGNORECASE
)
# handles, links and phone numbers (a 10-digit run inside a longer number or an asset id is not one); a TikTok
# *word* is not a mark (a word problem can be about TikTok ads), a `TikTok @handle` is
BRANDING_LEFT = r"tik ?tok ?@|@thpt|zalo|facebook|fanpage|https?://|www\.|(^|[^0-9a-f-])0[0-9]{9}([^0-9a-f-]|$)"


def flag_title(title: str) -> bool:
    return bool(SUSPICIOUS_TITLE.search(title or ""))


async def collect(tenant_slug: str, days: int) -> dict[str, Any]:
    from sqlalchemy import text

    from app.cli import _tenant_id_by_slug
    from app.platform.tenancy import tenant_transaction

    tenant_id = await _tenant_id_by_slug(tenant_slug)
    if tenant_id is None:
        raise SystemExit(f"NO_SUCH_TENANT {tenant_slug!r}")
    async with tenant_transaction(tenant_id) as s:
        docs = (
            await s.execute(
                text(
                    "SELECT id, title, created_at, inferred_metadata_json AS m FROM source_documents "
                    "WHERE tenant_id = :t AND inferred_metadata_json ? 'exam' "
                    "AND created_at >= now() - make_interval(days => :d) ORDER BY created_at"
                ),
                {"t": tenant_id, "d": days},
            )
        ).all()
        roots: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"papers": 0, "school": 0, "review": 0, "many_in_one": 0, "expected": 0, "stored": 0,
                     "unresolved": 0, "incomplete_papers": 0, "status": Counter(), "verification": Counter(),
                     "gate_codes": Counter(), "suspicious_titles": [], "branding_left": 0}
        )  # fmt: skip
        for d in docs:
            m, exam = d.m or {}, (d.m or {}).get("exam") or {}
            r = roots[str(m.get("subject_key") or "?")]
            r["papers"] += 1
            r["school" if exam.get("source_class") == "SCHOOL_EXAM" else "review"] += 1
            r["many_in_one"] += exam.get("kind") == "BO_DE"
            r["expected"] += int(m.get("expected_questions") or 0)
            r["stored"] += int(m.get("stored_questions") or 0)
            r["unresolved"] += int(m.get("unresolved_questions") or 0)
            r["incomplete_papers"] += not m.get("thpt_complete")
            if flag_title(str(exam.get("title") or d.title)) and len(r["suspicious_titles"]) < 15:
                r["suspicious_titles"].append(str(exam.get("title") or d.title))
            prefix = f"GDRIVE-{str(m.get('drive_file_id') or '')[:12]}-Q%"
            qs = (
                await s.execute(
                    text(
                        "SELECT q.id, q.publication_status, q.verification_status, "
                        "  EXISTS (SELECT 1 FROM question_versions v WHERE v.question_id = q.id "
                        "    AND (v.stem_json::text || coalesce(v.options_json::text, '')) ~* :brand) AS branded "
                        "FROM questions q WHERE q.tenant_id = :t AND q.stable_code LIKE :p"
                    ),
                    {"t": tenant_id, "p": prefix, "brand": BRANDING_LEFT},
                )
            ).all()
            for q in qs:
                r["status"][q.publication_status] += 1
                r["verification"][q.verification_status] += 1
                r["branding_left"] += bool(q.branded)
            if qs:
                events = (
                    await s.execute(
                        text(
                            "SELECT payload_json->'reason_codes' AS codes FROM outbox_events "
                            "WHERE tenant_id = :t "
                            "AND event_type IN ('question.quarantined', 'question.review.required') "
                            "AND aggregate_id = ANY(:ids)"
                        ),
                        {"t": tenant_id, "ids": [q.id for q in qs]},
                    )
                ).all()
                for e in events:
                    for code in e.codes or ():
                        r["gate_codes"][str(code)] += 1
    out: dict[str, Any] = {"tenant": tenant_slug, "days": days, "roots": {}}
    for key, r in sorted(roots.items()):
        r = {k: (dict(v.most_common()) if isinstance(v, Counter) else v) for k, v in r.items()}
        r["stored_rate"] = round(r["stored"] / r["expected"], 3) if r["expected"] else None
        out["roots"][key] = r
    total_papers = sum(r["papers"] for r in out["roots"].values())
    out["papers_per_day"] = round(total_papers / max(days, 1), 1)
    return out


def _print(report: dict[str, Any]) -> None:
    head = f"Drive exam harvest, last {report['days']} days ({report['tenant']})"
    print(f"{head}: {report['papers_per_day']} papers/day")
    for key, r in report["roots"].items():
        print(
            f"\n{key}: {r['papers']} papers ({r['school']} school, {r['review']} review, "
            f"{r['many_in_one']} many-in-one)"
            f" | questions {r['stored']}/{r['expected']} stored ({r['stored_rate']}) | unresolved {r['unresolved']}"
            f" | incomplete papers {r['incomplete_papers']}"
        )
        print(f"  status {r['status']}  verification {r['verification']}")
        if r["gate_codes"]:
            print(f"  gate held back: {r['gate_codes']}")
        if r["branding_left"]:
            print(f"  questions still carrying third-party marks: {r['branding_left']}")
        for t in r["suspicious_titles"]:
            print(f"  ? title: {t}")


async def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tenant", default="h2edu-demo")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--json-out")
    args = p.parse_args(argv)
    report = await collect(args.tenant, args.days)
    _print(report)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
