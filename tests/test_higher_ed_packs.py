"""ĐGNL HSA / V-ACT, ĐGTD TSA and Đại học đại cương (`app/domain/packs`): the exam structures are right, every
standard blueprint matrix adds up exactly and validates against its framework, the seed is idempotent, and the
frameworks and their templates are readable from the public catalogue API (no sign-in)."""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.cli import main as cli_main
from app.cli import seed_higher_ed
from app.contracts.blueprints import BlueprintContract
from app.db import SessionLocal
from app.domain.packs import ACADEMIC_PACKS, DHDC_PACK, HSA_PACK, TSA_PACK, VACT_PACK, build_matrix_cells
from app.domain.packs.dai_hoc_dai_cuong import COURSES
from app.domain.packs.model import _split
from app.main import app
from app.modules.frameworks.public import validate_blueprint
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction

# --- the exam structures (pure) -------------------------------------------------------------------------------------


def test_hsa_is_150_questions_in_195_minutes_with_a_choice_of_science_or_english():
    full = {s.subject_code: s for s in HSA_PACK.frameworks}
    for subject in ("FULL_KHOA_HOC", "FULL_TIENG_ANH"):
        spec = full[subject]
        assert (spec.total_questions, spec.duration_seconds, spec.total_points) == (150, 195 * 60, Decimal("150.00"))
        assert [s.question_count for s in spec.sections] == [50, 50, 50]
    assert [s.section_code for s in full["FULL_KHOA_HOC"].sections][-1] == "KHOA_HOC"
    assert [s.section_code for s in full["FULL_TIENG_ANH"].sections][-1] == "TIENG_ANH"
    # the per-part practice tests take the official part times: 75 + 60 + 60 = 195
    parts = [full[c].duration_seconds for c in ("TOAN_XU_LY_SO_LIEU", "VAN_HOC_NGON_NGU", "KHOA_HOC")]
    assert sum(parts) == 195 * 60


def test_vact_is_120_questions_in_150_minutes_on_a_1200_scale():
    full = VACT_PACK.framework("FULL")
    assert (full.total_questions, full.duration_seconds, full.total_points) == (120, 150 * 60, Decimal("1200.00"))
    assert {s.section_code: s.question_count for s in full.sections} == {
        "TIENG_VIET": 30,
        "TIENG_ANH": 30,
        "TOAN_HOC": 30,
        "TU_DUY_KHOA_HOC": 30,
    }
    assert VACT_PACK.scoring_rules["estimate"] is True, "an IRT-weighted official score is not invented"


def test_tsa_is_three_thinking_parts_in_150_minutes():
    full = TSA_PACK.framework("FULL")
    assert TSA_PACK.framework_code == "DGTD_TSA"
    assert (full.total_questions, full.duration_seconds, full.total_points) == (100, 150 * 60, Decimal("100.00"))
    assert [(s.section_code, s.question_count) for s in full.sections] == [
        ("TU_DUY_TOAN_HOC", 40),
        ("TU_DUY_DOC_HIEU", 20),
        ("TU_DUY_KHOA_HOC", 40),
    ]


def test_university_general_courses_cover_the_three_groups_on_a_10_point_scale():
    assert {code for code in COURSES} == {
        "GIAI_TICH_1", "GIAI_TICH_2", "DAI_SO_TUYEN_TINH", "XAC_SUAT_THONG_KE", "VAT_LY_DAI_CUONG",
        "LAP_TRINH_C", "LAP_TRINH_PYTHON", "CTDL_GIAI_THUAT",
        "MICROECONOMICS", "MACROECONOMICS", "NGUYEN_LY_KE_TOAN",
    }  # fmt: skip
    for spec in DHDC_PACK.frameworks:
        assert spec.total_points == Decimal("10.00"), spec.subject_code
        assert [s.section_code for s in spec.sections] == ["PART_I_MCQ", "PART_IV_ESSAY"]
        assert spec.sections[1].item_type.value == "ESSAY"


@pytest.mark.parametrize("pack", ACADEMIC_PACKS, ids=lambda p: p.code)
def test_every_standard_matrix_adds_up_and_validates_against_its_framework(pack):
    codes = [n.code for n in pack.topics]
    assert len(codes) == len(set(codes)), "topic codes are unique"
    assert all(c.split(".")[0] == pack.taxonomy_root_prefix for c in codes), "one taxonomy root per pack"
    assert {bp.subject_code for bp in pack.blueprints} == {f.subject_code for f in pack.frameworks}
    for bp in pack.blueprints:
        spec = pack.framework(bp.subject_code)
        cells = build_matrix_cells(spec, bp.topics_by_section, bp.level_mix)
        for sec in spec.sections:
            in_section = [
                c
                for c in cells
                if c.taxonomy_node_code in bp.topics_by_section[sec.section_code] and c.item_type == sec.item_type
            ]
            assert sum(c.required_count for c in in_section) == sec.question_count, (bp.name, sec.section_code)
        assert set(c.taxonomy_node_code for c in cells) <= set(codes), "the matrix only names topics of the pack"
        contract = BlueprintContract(
            framework_code=pack.framework_code,
            subject_code=spec.subject_code,
            duration_seconds=spec.duration_seconds,
            total_points=spec.total_points,
            sections=spec.sections,
            matrix_cells=cells,
        )
        assert validate_blueprint(contract, spec) == (), bp.name
        assert build_matrix_cells(spec, bp.topics_by_section, bp.level_mix) == cells, "deterministic"


def test_the_split_is_exact_and_fair():
    assert _split(50, [1] * 5) == [10, 10, 10, 10, 10]
    assert _split(7, [3, 4, 2, 1]) == [2, 3, 1, 1]
    assert sum(_split(13, [3, 4, 2, 1])) == 13
    assert _split(0, [1, 1]) == [0, 0]
    with pytest.raises(ValueError):
        _split(3, [0, 0])


# --- seed + public API (database) -----------------------------------------------------------------------------------


async def _seed() -> dict:
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        return await seed_higher_ed(session)


async def _counts() -> dict[str, int]:
    async with SessionLocal() as session:
        return {
            table: (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
            for table in (
                "assessment_frameworks", "framework_versions", "blueprints", "taxonomy_nodes", "vertical_packs",
            )  # fmt: skip
        }


def test_seeding_is_idempotent_and_the_catalogue_is_public():
    first = asyncio.run(_seed())
    after_first = asyncio.run(_counts())
    second = asyncio.run(_seed())
    assert asyncio.run(_counts()) == after_first, "a second run creates nothing"
    for code, rep in first.items():
        assert rep["topics"]["created"] == rep["topics"]["total"] > 0, code
        assert rep["blueprint_templates"]["created"] == rep["blueprint_templates"]["total"] > 0, code
        assert rep["vertical_pack_created"] is True
        assert second[code]["topics"]["created"] == 0
        assert second[code]["blueprint_templates"]["created"] == 0
        assert second[code]["vertical_pack_created"] is False

    client = TestClient(app)  # no Authorization header: the catalogue is public
    listed = client.get("/api/v1/assessment-frameworks", params={"code_prefix": "DGNL"})
    assert listed.status_code == 200, listed.text
    assert listed.headers["cache-control"].startswith("public")
    assert [f["code"] for f in listed.json()] == ["DGNL_HSA", "DGNL_VACT"]

    for code, subject, questions, minutes in (
        ("DGNL_HSA", "FULL_KHOA_HOC", 150, 195),
        ("DGNL_VACT", "FULL", 120, 150),
        ("DGTD_TSA", "FULL", 100, 150),
        ("DHDC", "GIAI_TICH_1", 24, 90),
    ):
        detail = client.get(f"/api/v1/assessment-frameworks/{code}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        version = next(v for v in body["framework"]["versions"] if v["subject_code"] == subject)
        assert (version["total_questions"], version["duration_seconds"]) == (questions, minutes * 60)
        template = next(t for t in body["blueprint_templates"] if t["subject_code"] == subject)
        assert template["tenant_id"] == str(SYSTEM_PUBLIC_TENANT_ID)
        assert sum(c["required_count"] for c in template["matrix_cells"]) == questions
        assert "answer" not in json.dumps(body).lower()

    assert client.get("/api/v1/assessment-frameworks/NO_SUCH").status_code == 404
    assert client.get("/api/v1/assessment-frameworks/bad-code!").status_code == 404
    assert client.get("/api/v1/assessment-frameworks", params={"code_prefix": "x%"}).status_code == 422


def test_cli_dry_run_writes_nothing_and_apply_writes_once(capsys):
    before = asyncio.run(_counts())
    assert cli_main(["seed-higher-ed"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["mode"] == "dry-run" and set(dry["packs"]) == {p.code for p in ACADEMIC_PACKS}
    assert asyncio.run(_counts()) == before, "a dry run is rolled back"
    assert cli_main(["seed-higher-ed", "--apply"]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "apply"
    assert asyncio.run(_counts()) != before
    assert cli_main(["seed-higher-ed", "--apply", "--dry-run"]) == 2
