"""The shape of an academic pack (ĐGNL / ĐGTD, Đại học đại cương) and the deterministic blueprint-matrix builder.

Pure data, no I/O: `app.modules.frameworks` (C03) seeds the frameworks, scoring rules and blueprint templates, the CLI
seeds the topic tree through `taxonomy` (B05) and the pack through `vertical_packs` (G06).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.contracts.blueprints import BlueprintMatrixCell, CognitiveLevel, FrameworkSpecContract, SectionSpecContract
from app.contracts.enums import QuestionItemType

# share of each cognitive level in a section (NB nhận biết, TH thông hiểu, VD vận dụng, VDC vận dụng cao)
DEFAULT_LEVEL_MIX: tuple[tuple[CognitiveLevel, int], ...] = (("NB", 3), ("TH", 4), ("VD", 2), ("VDC", 1))


@dataclass(frozen=True)
class TopicNode:
    code: str  # dotted, globally unique in the system tenant: "HSA.TOAN.DAI_SO"
    name: str
    node_type: str  # DOMAIN | SUBJECT | TOPIC
    parent_code: str | None = None


@dataclass(frozen=True)
class BlueprintTemplate:
    """A standard exam matrix for one framework subject: its sections spread over topics and cognitive levels."""

    name: str
    subject_code: str
    topics_by_section: Mapping[str, tuple[str, ...]]
    level_mix: tuple[tuple[CognitiveLevel, int], ...] = DEFAULT_LEVEL_MIX


@dataclass(frozen=True)
class AcademicPack:
    code: str  # vertical pack code
    name: str
    taxonomy_root_prefix: str
    framework_code: str
    framework_name: str
    version_code: str
    scoring_code: str
    scoring_rules: Mapping[str, Any]
    frameworks: tuple[FrameworkSpecContract, ...]
    topics: tuple[TopicNode, ...]
    blueprints: tuple[BlueprintTemplate, ...]
    extra_manifest: Mapping[str, Any] = field(default_factory=dict)

    def framework(self, subject_code: str) -> FrameworkSpecContract:
        for spec in self.frameworks:
            if spec.subject_code == subject_code:
                return spec
        raise KeyError(f"{self.framework_code} has no subject {subject_code}")


def section(
    code: str, item_type: QuestionItemType, count: int, points: str, allowed: Sequence[QuestionItemType] = ()
) -> SectionSpecContract:
    allowed_types = tuple(allowed)
    if allowed_types and item_type not in allowed_types:
        allowed_types = (item_type, *allowed_types)
    return SectionSpecContract(
        section_code=code,
        item_type=item_type,
        question_count=count,
        points_per_question=Decimal(points),
        allowed_item_types=allowed_types,
    )


def framework(
    code: str, subject: str, minutes: float, sections: Sequence[SectionSpecContract], total_points: str | None = None
) -> FrameworkSpecContract:
    """A framework subject; the total is the sum of the sections unless the pack states its own scale."""
    secs = tuple(sections)
    points = Decimal(total_points) if total_points else sum((s.section_points for s in secs), Decimal("0"))
    return FrameworkSpecContract(
        framework_code=code,
        subject_code=subject,
        duration_seconds=round(minutes * 60),
        total_questions=sum(s.question_count for s in secs),
        total_points=points.quantize(Decimal("0.01")),
        sections=secs,
    )


def topic_tree(
    root_code: str, root_name: str, subjects: Mapping[str, tuple[str, Sequence[tuple[str, str]]]]
) -> tuple[TopicNode, ...]:
    """`ROOT` (DOMAIN) -> `ROOT.SUBJECT` (SUBJECT) -> `ROOT.SUBJECT.TOPIC` (TOPIC), parents first."""
    nodes = [TopicNode(root_code, root_name, "DOMAIN")]
    for subject_code, (subject_name, topics) in subjects.items():
        subject_full = f"{root_code}.{subject_code}"
        nodes.append(TopicNode(subject_full, subject_name, "SUBJECT", root_code))
        nodes.extend(TopicNode(f"{subject_full}.{t}", name, "TOPIC", subject_full) for t, name in topics)
    return tuple(nodes)


def topics_of(nodes: Sequence[TopicNode], subject_full_code: str) -> tuple[str, ...]:
    return tuple(n.code for n in nodes if n.parent_code == subject_full_code)


def _split(total: int, weights: Sequence[int]) -> list[int]:
    """Largest-remainder split of `total` by integer `weights` (ties go to the earlier weight): sums to `total`."""
    wsum = sum(weights)
    if wsum <= 0:
        raise ValueError("weights must sum to a positive number")
    exact = [total * w / wsum for w in weights]
    base = [int(x) for x in exact]
    order = sorted(range(len(weights)), key=lambda i: (-(exact[i] - base[i]), i))
    for i in order[: total - sum(base)]:
        base[i] += 1
    return base


def build_matrix_cells(
    spec: FrameworkSpecContract,
    topics_by_section: Mapping[str, Sequence[str]],
    level_mix: Sequence[tuple[CognitiveLevel, int]] = DEFAULT_LEVEL_MIX,
) -> tuple[BlueprintMatrixCell, ...]:
    """Spread every section's questions evenly over its topics, then each topic's over the cognitive levels.

    Deterministic, and every section's cells sum to exactly its `question_count` (largest remainder twice)."""
    cells: list[BlueprintMatrixCell] = []
    for sec in spec.sections:
        topics = tuple(topics_by_section.get(sec.section_code, ()))
        if not topics:
            raise ValueError(f"section {sec.section_code} of {spec.subject_code} has no topics")
        for topic, per_topic in zip(topics, _split(sec.question_count, [1] * len(topics)), strict=True):
            levels = _split(per_topic, [w for _, w in level_mix])
            for (level, _), count in zip(level_mix, levels, strict=True):
                if count:
                    cells.append(
                        BlueprintMatrixCell(
                            taxonomy_node_code=topic,
                            cognitive_level=level,
                            item_type=sec.item_type,
                            required_count=count,
                        )
                    )
    return tuple(cells)
