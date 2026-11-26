"""A Word file of text and Word equations is read from its OOXML: no LibreOffice conversion (15-25 s a file)."""

from __future__ import annotations

import io
import zipfile

import pytest

from app.modules.parsers.internal import service as parser_service

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx(body: str, extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types></Types>')
        zf.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {W}><w:body>{body}</w:body></w:document>')
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def _p(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


PAPER = "".join(
    _p(t)
    for t in (
        "Câu 1. Hàm số nào sau đây đồng biến trên R?",
        "A. y = x", "B. y = -x", "C. y = 1", "D. y = -2x",
        "Câu 2. Tập xác định của hàm số y = 1/x là",
        "A. R", "B. R \\ {0}", "C. (0; +∞)", "D. [0; +∞)",
    )
)  # fmt: skip


def test_text_only_word_files_are_told_apart_from_files_with_objects_or_pictures() -> None:
    assert parser_service.docx_is_text_only(_docx(PAPER))
    assert not parser_service.docx_is_text_only(_docx(PAPER + '<w:p><w:r><w:object w:dxaOrig="1"/></w:r></w:p>'))
    assert not parser_service.docx_is_text_only(_docx(PAPER + "<w:p><w:r><w:drawing/></w:r></w:p>"))
    assert not parser_service.docx_is_text_only(_docx(PAPER, {"word/embeddings/oleObject1.bin": b"x"}))
    assert not parser_service.docx_is_text_only(_docx(PAPER, {"word/media/image1.png": b"x"}))
    assert not parser_service.docx_is_text_only(b"not a zip")


def test_the_questions_of_a_text_only_word_file_are_read_without_libreoffice(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def converter(raw: bytes, *, filename: str = "") -> bytes | None:
        calls.append(filename)
        return None

    monkeypatch.setattr(parser_service, "convert_office_bytes_to_pdf", converter)
    artifact = parser_service.extract_exam_structure_from_asset(
        mime_type=parser_service.DOCX_MIME, filename="de.docx", raw_bytes=_docx(PAPER)
    )
    assert calls == []
    assert [q.question_no for s in artifact.sections for q in s.questions] == [1, 2]

    # a file with a picture still goes through the rendered PDF (its figures are cut from it)
    parser_service.extract_exam_structure_from_asset(
        mime_type=parser_service.DOCX_MIME, filename="hinh.docx",
        raw_bytes=_docx(PAPER, {"word/media/image1.png": b"x"}),
    )  # fmt: skip
    # and the BBox review, which shows the pages, always gets them
    parser_service.extract_exam_structure_and_pdf_from_asset(
        mime_type=parser_service.DOCX_MIME, filename="review.docx", raw_bytes=_docx(PAPER)
    )
    assert calls == ["hinh.docx", "review.docx"]


def test_thpt_ingest_skips_libreoffice_for_text_only_word_files(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from app.infrastructure.ai_solver import AiSolver
    from app.modules.drive_sync.internal import thpt_ingest
    from app.modules.drive_sync.internal.public_drive import PublicDriveEntry
    from app.modules.drive_sync.internal.thpt_manifest import DriveIngestUnit, MappedDriveTarget
    from tests.ai_fakes import ai_settings

    raw = _docx(PAPER)
    lo_calls: list[str] = []

    def fake_convert(raw_b: bytes, *, filename: str = "") -> bytes | None:
        lo_calls.append(filename)
        return None

    monkeypatch.setattr(parser_service, "convert_office_bytes_to_pdf", fake_convert)
    monkeypatch.setattr(thpt_ingest, "convert_office_bytes_to_pdf", fake_convert)
    monkeypatch.setattr(thpt_ingest, "read_docx_formulas", lambda _r: {})

    class FakeClient:
        async def download(self, file_id: str, *, max_bytes: int = 0) -> bytes:
            return raw

    class FakeSession:
        """An empty database: no earlier document version, content item or question code for this file.

        `_prepare_unit` reads its dedup rows as `.mappings().first()`, `.scalar_one_or_none()` and `.scalars().all()`.
        """

        async def execute(self, *args, **kwargs):
            return SimpleNamespace(
                scalar_one_or_none=lambda: None,
                mappings=lambda: SimpleNamespace(first=lambda: None, all=lambda: []),
                scalars=lambda: SimpleNamespace(all=lambda: [], first=lambda: None),
            )

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def fake_tx(*args, **kwargs):
        yield FakeSession()

    monkeypatch.setattr(thpt_ingest, "tenant_transaction", fake_tx)

    async def fake_solve_each(solver, items, **kw):
        # `solve_each` returns one prepared question per (question, hints) item, in order (`_solve_by_dang` zips them
        # strictly with the pending indices); the content is not under test here, only that no LibreOffice ran.
        return [SimpleNamespace(raw=rq) for rq, _hints in items]

    monkeypatch.setattr(thpt_ingest, "solve_each", fake_solve_each)

    unit = DriveIngestUnit(
        primary=PublicDriveEntry(
            id="1234567890",
            name="de_thuan_chu.docx",
            is_folder=False,
            mime_type=parser_service.DOCX_MIME,
            folder_path="/T",
        ),
        solution_companion=None,
        target=MappedDriveTarget(
            subject_key="MATH_10",
            curriculum_version_code="K12_TOAN_10",
            curriculum_node_code=None,
            taxonomy_code_path="k12.math.toan_10",
            difficulty_hint=None,
            doc_role="PRACTICE",
            canonical_group="de_thuan_chu",
            variant_kind="PRIMARY",
        ),
    )
    maps = thpt_ingest._ScopeMaps((), {}, {}, {}, {})
    res = asyncio.run(
        thpt_ingest._prepare_unit(
            unit, client=FakeClient(), solver=AiSolver(ai_settings()), maps=maps,
            tenant_id=thpt_ingest.SYSTEM_PUBLIC_TENANT_ID,
        )  # fmt: skip
    )
    assert lo_calls == []
    assert not isinstance(res, thpt_ingest.ThptUnitOutcome)
