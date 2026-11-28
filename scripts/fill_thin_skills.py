"""E03 for the practice bank: top up the thin "dạng" (taxonomy SKILL nodes) with AI-written similar questions.

    python scripts/fill_thin_skills.py                                  # plan only: thin skills, no AI call
    python scripts/fill_thin_skills.py --apply --max-skills 5           # write, verify, store as DRAFT
    python scripts/fill_thin_skills.py --apply --target 20 --per-source 2

For each skill of the tenant with fewer than `--target` usable questions:

1. pick up to `--sources` published, verified, keyed questions of the skill (no figure: a figure cannot be redrawn);
2. `generation.write_similar`: the same item type, knowledge and level, other numbers / context, worked solution;
3. `generation.check_variants`: each new question is checked WITHOUT its own key, by the SymPy sandbox (numeric
   answers, H-02) and by an independent AI solve (every keyed type); a different answer flags it DISPUTED;
4. only VERIFIED variants are kept (`--keep-disputed` keeps the rest for a reviewer, flagged);
5. `questions.ingest_question` stores each as a DRAFT `SIM-AI-...` question of the skill and lesson (dedup on content
   hash), `rights_status = PENDING_REVIEW`, the source questions in `rationale.anchor_question_ids`. The draft enters
   the question pipeline; nothing is published without a human review (E03: 0% direct publish).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import socket
import sys
import uuid
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from sqlalchemy import text  # noqa: E402

# Windows asyncio + asyncpg may pick IPv6 ::1 for "localhost" while Postgres binds 127.0.0.1.
_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = (  # type: ignore[assignment]
    lambda h, p, f=0, t=0, pr=0, fl=0: _orig_getaddrinfo(
        "127.0.0.1" if h == "localhost" else h, p, socket.AF_INET if h == "localhost" else f, t, pr, fl
    )
)

KEYED_TYPES = ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC")
PROMPT_TAG = "fill_thin_skills/v1"


@dataclass(frozen=True, slots=True)
class ThinSkill:
    skill_id: uuid.UUID
    code: str
    name: str
    lesson_id: uuid.UUID | None
    usable: int


@dataclass(frozen=True, slots=True)
class SourceQuestion:
    question_id: uuid.UUID
    item_type: str
    difficulty: str
    stem: str
    options: tuple[str, ...]
    answer: str | None


_THIN_SQL = """
WITH nv AS (
    SELECT DISTINCT ON (taxonomy_node_id) taxonomy_node_id, name FROM taxonomy_node_versions
    ORDER BY taxonomy_node_id, version_no DESC
)
SELECT n.id, n.code, nv.name,
       (array_agg(q.curriculum_node_id) FILTER (WHERE q.curriculum_node_id IS NOT NULL))[1] AS lesson,
       count(DISTINCT v.content_hash) AS usable
FROM questions q
JOIN question_versions v ON v.id = q.current_version_id
JOIN taxonomy_nodes n ON n.id = q.primary_taxonomy_node_id AND n.node_type = 'SKILL'
LEFT JOIN nv ON nv.taxonomy_node_id = n.id
WHERE q.tenant_id = :tenant AND q.publication_status = 'PUBLISHED' AND q.verification_status = 'VERIFIED'
  AND q.item_type = ANY(CAST(:types AS varchar[]))
GROUP BY n.id, n.code, nv.name
HAVING count(DISTINCT v.content_hash) < :target
ORDER BY count(DISTINCT v.content_hash), n.code
"""

_SOURCES_SQL = """
SELECT q.id, q.item_type, q.difficulty_level, v.stem_json, v.options_json, a.answer_schema
FROM questions q
JOIN question_versions v ON v.id = q.current_version_id
JOIN question_version_answers a ON a.question_version_id = v.id
WHERE q.tenant_id = :tenant AND q.primary_taxonomy_node_id = :skill
  AND q.publication_status = 'PUBLISHED' AND q.verification_status = 'VERIFIED'
  AND q.item_type = ANY(CAST(:types AS varchar[]))
  AND coalesce((a.rationale_json->>'figure_count')::int, 0) = 0
  AND NOT (v.stem_json ? 'media')
ORDER BY q.difficulty_level DESC, q.id
LIMIT :n
"""


def _answer_text(item_type: str, schema: Any) -> str | None:
    if not isinstance(schema, dict):
        return None
    if item_type == "SINGLE_CHOICE":
        return schema.get("correct_option")
    if item_type == "CLUSTER_TRUE_FALSE" and isinstance(schema.get("statements"), dict):
        return json.dumps(schema["statements"], sort_keys=True)
    value = schema.get("value")
    return None if value is None else str(value)


async def find_thin_skills(session: Any, tenant_id: uuid.UUID, *, target: int) -> list[ThinSkill]:
    rows = await session.execute(text(_THIN_SQL), {"tenant": tenant_id, "types": list(KEYED_TYPES), "target": target})
    return [ThinSkill(r.id, r.code, r.name or r.code, r.lesson, int(r.usable)) for r in rows]


async def load_sources(session: Any, tenant_id: uuid.UUID, skill_id: uuid.UUID, n: int) -> list[SourceQuestion]:
    rows = await session.execute(
        text(_SOURCES_SQL), {"tenant": tenant_id, "skill": skill_id, "types": list(KEYED_TYPES), "n": n}
    )
    out = []
    for r in rows:
        stem = (r.stem_json or {}).get("text") if isinstance(r.stem_json, dict) else None
        if not stem:
            continue
        opts = tuple(str(o.get("text") or "") for o in (r.options_json or []) if isinstance(o, dict))
        answer = _answer_text(r.item_type, r.answer_schema)
        out.append(SourceQuestion(r.id, r.item_type, r.difficulty_level, stem, opts, answer))
    return out


def stable_code_for(skill_code: str, stem: str) -> str:
    digest = hashlib.sha256(stem.encode()).hexdigest()[:10].upper()
    slug = "".join(c if c.isalnum() else "-" for c in skill_code.upper())[:40].strip("-")
    return f"SIM-AI-{slug}-{digest}"


async def run(args: argparse.Namespace) -> int:
    from app.infrastructure.ai_solver import AiSolver, TaxonomyHint
    from app.modules.generation.public import SourceSlot, check_variants, write_similar
    from app.modules.quality.public import verify_numeric_answer
    from app.modules.questions.public import OptionInput, ingest_question
    from app.platform.tenancy import DbRole, tenant_transaction

    async with tenant_transaction(uuid.UUID(int=0), role=DbRole.APP_RW) as s:  # tenant lookup only (no RLS table)
        tenant_id = await s.scalar(text("SELECT id FROM tenants WHERE slug = :s"), {"s": args.tenant})
    if tenant_id is None:
        print(f"tenant {args.tenant!r} not found", file=sys.stderr)
        return 2
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        thin = await find_thin_skills(session, tenant_id, target=args.target)
    thin = [t for t in thin if t.usable >= 1][: args.max_skills]
    need = sum(max(0, args.target - t.usable) for t in thin)
    print(f"{len(thin)} dạng dưới {args.target} câu (cần thêm ~{need} câu). "
          f"Ước tính lượt gọi AI: ~{need // 3 + 1} lượt viết + ~{need} lượt giải kiểm chứng.")  # fmt: skip
    for t in thin[:40]:
        print(f"  {t.usable:3d} câu  {t.code:32s} {t.name[:70]}")
    if not args.apply:
        print("chạy thử — không gọi AI, không ghi gì. Thêm --apply để sinh câu.")
        return 0

    solver = AiSolver(numeric_checker=verify_numeric_answer)
    totals: dict[str, int] = defaultdict(int)
    creator = uuid.UUID(args.operator_user_id) if args.operator_user_id else None
    for t in thin:
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            sources = await load_sources(session, tenant_id, t.skill_id, args.sources)
            if creator is None:
                creator = await session.scalar(
                    text(
                        "SELECT user_id FROM memberships "
                        "WHERE tenant_id = :t AND 'CONTENT_AUTHOR' = ANY(roles) LIMIT 1"
                    ),
                    {"t": tenant_id},
                )
        if not sources:
            totals["skill_without_source"] += 1
            continue
        slots = [SourceSlot(ref=i, item_type=s.item_type, stem_text=s.stem, options=s.options, answer=s.answer)
                 for i, s in enumerate(sources)]  # fmt: skip
        hint = TaxonomyHint(id=t.skill_id, code=t.code, name=t.name)
        variants = await write_similar(solver, slots, variation_count=args.per_source, hints=[hint])
        checked = await check_variants(solver, variants, numeric_checker=verify_numeric_answer)
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            for v in checked:
                totals[f"flag:{v.verification_flag}"] += 1
                if v.verification_flag != "VERIFIED" and not args.keep_disputed:
                    continue
                if v.answer_schema is None:
                    continue
                anchor = sources[v.ref] if 0 <= v.ref < len(sources) else sources[0]
                level = v.difficulty_level if v.difficulty_level in ("NB", "TH", "VD", "VDC") else anchor.difficulty
                rationale = {
                    "answer_source": "AI_SIMILAR",
                    "prompt_version": PROMPT_TAG,
                    "solution_steps": v.solution_steps,
                    "anchor_question_ids": [str(anchor.question_id)],
                    "verification_flag": v.verification_flag,
                    "dispute_reasons": list(v.dispute_reasons),
                    "numeric_check": v.numeric_check,
                    "ai_provider": v.provider,
                }
                ingested = await ingest_question(
                    session, tenant_id=tenant_id, created_by=creator, stable_code=stable_code_for(t.code, v.stem_text),
                    item_type=v.item_type, stem_text=v.stem_text.strip(), answer_schema=v.answer_schema,
                    options=tuple(OptionInput(key=k, text=x) for k, x in v.options),
                    difficulty_level=level,
                    rationale=rationale, primary_taxonomy_node_id=t.skill_id, curriculum_node_id=t.lesson_id,
                    rights_status="PENDING_REVIEW", correlation_id=f"fill-thin-skills-{t.code}",
                )  # fmt: skip
                totals["stored" if ingested.created else "duplicate"] += 1
        print(f"  {t.code}: {sum(1 for v in checked if v.verification_flag == 'VERIFIED')}/{len(checked)} VERIFIED")
    print("Tổng:", dict(totals))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Top up thin skills (dạng) with AI similar questions (E03).")
    p.add_argument("--tenant", default="h2edu-demo")
    p.add_argument("--target", type=int, default=20, help="usable questions wanted per skill (default 20)")
    p.add_argument("--max-skills", type=int, default=1000, help="skills handled this run")
    p.add_argument("--sources", type=int, default=3, help="source questions per skill")
    p.add_argument("--per-source", type=int, default=3, help="variants per source question (max 3)")
    p.add_argument("--keep-disputed", action="store_true", help="also store DISPUTED/UNVERIFIED variants (flagged)")
    p.add_argument("--operator-user-id", help="recorded as creator (default: a CONTENT_AUTHOR of the tenant)")
    p.add_argument("--apply", action="store_true", help="call the AI and store drafts (default: plan only)")
    return asyncio.run(run(p.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
