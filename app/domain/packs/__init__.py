"""Academic packs beyond K-12 (pure data): ĐGNL / ĐGTD (HSA, V-ACT, TSA) and Đại học đại cương (DHDC).

Each pack carries its assessment frameworks (C03), scoring rules, topic tree (B05 taxonomy) and standard blueprint
matrices. Seeded idempotently by `python -m app.cli seed-higher-ed`.
"""

from app.domain.packs.dai_hoc_dai_cuong import DHDC_PACK
from app.domain.packs.dgnl import DGNL_PACKS, HSA_PACK, TSA_PACK, VACT_PACK
from app.domain.packs.model import (
    AcademicPack,
    BlueprintTemplate,
    TopicNode,
    build_matrix_cells,
)

ACADEMIC_PACKS: tuple[AcademicPack, ...] = (*DGNL_PACKS, DHDC_PACK)

__all__ = [
    "ACADEMIC_PACKS",
    "DHDC_PACK",
    "HSA_PACK",
    "TSA_PACK",
    "VACT_PACK",
    "AcademicPack",
    "BlueprintTemplate",
    "TopicNode",
    "build_matrix_cells",
]
