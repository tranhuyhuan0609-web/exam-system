"""Study material per "Dạng": the blocks of a topic file as B01 drafts, and its "Dạng k" sections matched to the
SKILL nodes (`k12.<subject>.<grade>.cX.bY.dZ`) of the lesson they belong to.

Pure of the database: `thpt_ingest` (new files) and `content_backfill` (rows already stored) call it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.infrastructure.ai_solver import TaxonomyHint
from app.modules.content.public import ContentBlockDraft, ContentBlockType
from app.modules.parsers.public import DangStudySection, StudyGuideBlock

DEFAULT_EXAMPLE_HEADING = "Ví dụ minh họa"
_SKILL_SEGMENT = re.compile(r"d(\d+)(?:_\d+)?")
_DANG_PREFIX = re.compile(r"^\s*dạng\s+(?:\d+|[ivx]+)\s*[.:\-–—]?\s*", re.I)
# a title shares at least this share of its words with a node name to be that node, whatever its number
TITLE_MATCH_THRESHOLD = 0.5


def block_payload(block: StudyGuideBlock, source: Mapping[str, Any]) -> dict[str, Any]:
    """The `payload_json` of one block. A worked example shows its statement as `text` and its printed solution as
    `solution_md`, so the Study Hub and the Block Studio draw the solution in its own frame."""
    if block.block_type == "WORKED_EXAMPLE":
        payload: dict[str, Any] = {
            "heading": block.heading or DEFAULT_EXAMPLE_HEADING,
            "text": block.problem or block.text,
        }
        if block.solution:
            payload["solution_md"] = block.solution
    else:
        payload = {**({"heading": block.heading} if block.heading else {}), "text": block.text}
    return {**payload, "source": dict(source)}


def block_drafts(
    blocks: Sequence[StudyGuideBlock], *, fallback_text: str, source: Mapping[str, Any]
) -> tuple[ContentBlockDraft, ...]:
    """B01 drafts of `blocks` in order; no block at all is one THEORY_SUMMARY holding `fallback_text`."""
    if not blocks:
        return (
            ContentBlockDraft(
                block_order=0,
                block_type=ContentBlockType.THEORY_SUMMARY,
                payload_json={"text": fallback_text, "source": dict(source)},
            ),
        )
    return tuple(
        ContentBlockDraft(
            block_order=n, block_type=ContentBlockType(b.block_type), payload_json=block_payload(b, source)
        )
        for n, b in enumerate(blocks)
    )


def skill_children(hints: Iterable[TaxonomyHint], lesson: TaxonomyHint) -> tuple[TaxonomyHint, ...]:
    """The SKILL ("Dạng") nodes right under `lesson`, by their `dZ` code segment."""
    base = lesson.code_path or lesson.code
    out = []
    for h in hints:
        path = h.code_path or h.code
        head, _, last = path.rpartition(".")
        if head == base and _SKILL_SEGMENT.fullmatch(last):
            out.append(h)
    return tuple(sorted(out, key=lambda h: _skill_number(h) or 0))


def is_skill_node(hint: TaxonomyHint) -> bool:
    return _SKILL_SEGMENT.fullmatch((hint.code_path or hint.code).rpartition(".")[2]) is not None


def _skill_number(hint: TaxonomyHint) -> int | None:
    m = _SKILL_SEGMENT.fullmatch((hint.code_path or hint.code).rpartition(".")[2])
    return int(m.group(1)) if m else None


def _words(text: str) -> set[str]:
    plain = unicodedata.normalize("NFC", _DANG_PREFIX.sub("", text or "")).lower()
    return {w for w in re.findall(r"\w+", plain) if len(w) > 1 and not w.isdigit()}


@dataclass(frozen=True, slots=True)
class DangMatch:
    section: DangStudySection
    skill: TaxonomyHint | None  # None: the lesson has no node for it yet (the caller may create `d<index>`)
    by: str  # TITLE | NUMBER | NONE


def match_dang_sections(sections: Sequence[DangStudySection], children: Sequence[TaxonomyHint]) -> list[DangMatch]:
    """Each "Dạng k" section with the SKILL node it describes: the node whose name shares most of the section title's
    words (at least `TITLE_MATCH_THRESHOLD`), else the node numbered `dk`, else none."""
    out: list[DangMatch] = []
    for section in sections:
        if section.dang_index is None:
            continue
        title = _words(section.dang_title)
        best: tuple[float, TaxonomyHint] | None = None
        for child in children:
            name = _words(child.name)
            if not title or not name:
                continue
            score = len(title & name) / min(len(title), len(name))
            if best is None or score > best[0]:
                best = (score, child)
        if best is not None and best[0] >= TITLE_MATCH_THRESHOLD:
            out.append(DangMatch(section, best[1], "TITLE"))
            continue
        numbered = next((c for c in children if _skill_number(c) == section.dang_index), None)
        out.append(DangMatch(section, numbered, "NUMBER" if numbered is not None else "NONE"))
    return out


def match_file_dang_hint(dang_title: str, children: Sequence[TaxonomyHint]) -> TaxonomyHint | None:
    """Resolve a single-Dạng filename title against existing SKILL children by semantic title first."""
    digits = re.search(r"dạng\s*(\d+)", dang_title, re.I)
    idx = int(digits.group(1)) if digits else 1
    matches = match_dang_sections([DangStudySection(dang_index=idx, dang_title=dang_title, blocks=())], children)
    return matches[0].skill if matches else None


def rebuild_study_text(blocks: Iterable[Mapping[str, Any]]) -> str:
    """The text of stored blocks put back together with their headings, so it can be split again (backfill)."""
    parts: list[str] = []
    for block in sorted(blocks, key=lambda b: int(b.get("block_order") or 0)):
        payload = block.get("payload_json") or {}
        heading = str(payload.get("heading") or "").strip()
        body = str(payload.get("text") or "").strip()
        if block.get("block_type") == "WORKED_EXAMPLE":
            head = heading if heading and heading != DEFAULT_EXAMPLE_HEADING else "Ví dụ"
            solution = str(payload.get("solution_md") or payload.get("solution") or "").strip()
            parts.append(f"{head}: {body}" + (f"\nLời giải:\n{solution}" if solution else ""))
        elif heading:
            parts.append(f"{heading}:\n{body}")
        else:
            parts.append(body)
    return "\n".join(p for p in parts if p.strip())
