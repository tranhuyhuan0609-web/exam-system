"""Library: Google Drive sync (folders, rights, AI import targets) and access for teachers with Pro."""

import asyncio
import unicodedata
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.infrastructure.storage import get_bronze_storage, get_storage
from app.main import app
from app.models import Category, ImportJob, LibraryDocument, LibraryKind, LibraryStatus, User, UserRole
from app.pipeline.adapters.drive import FOLDER, DriveFile
from app.pipeline.adapters.memory import MemoryRawStore
from app.pipeline.use_cases.drive_sync import DriveSource, sync_drive

EXAMS = unicodedata.normalize("NFD", "9. FULL ĐỀ THI THPTQG2024 (BỘ GD&ĐT)")  # Drive may store decomposed names


class FakeDrive:
    def __init__(self):
        self.tree = {
            "root": [
                DriveFile("f-exams", EXAMS, FOLDER),
                DriveFile("f-books", "8. KHO SÁCH CHƯƠNG TRÌNH MỚI", FOLDER),
                DriveFile("f-k10", "1. Khối 10 - Chương trình mới", FOLDER),
            ],
            "f-exams": [
                DriveFile("f-math", "Môn Toán", FOLDER),
                DriveFile("x-chem", "Đề Hóa học mã 201.pdf", "application/pdf", 9, "m1"),
                DriveFile("x-zip", "all.zip", "application/zip", 9, "m2"),
            ],
            "f-math": [DriveFile("x-math", "Đề Toán mã 101.pdf", "application/pdf", 9, "m3")],
            "f-books": [DriveFile("x-book", "SGK Toán 10.pdf", "application/pdf", 9, "m4")],
            "f-k10": [DriveFile("x-doc", "Chuyên đề hàm số", "application/vnd.google-apps.document", 0, None)],
        }
        self.downloads = []

    async def children(self, folder_id):
        return self.tree.get(folder_id, [])

    async def download(self, file):
        self.downloads.append(file.id)
        mime = "application/pdf" if file.mime == "application/vnd.google-apps.document" else file.mime
        return b"%PDF-1.4 " + file.id.encode(), mime


SOURCE = DriveSource.model_validate(
    {
        "source_id": "demo",
        "name": "Demo",
        "folder_id": "root",
        "include": [
            {
                "folder": "9. FULL ĐỀ THI THPTQG2024 (BỘ GD&ĐT)",
                "kind": "EXAM",
                "status": "PUBLISHED",
                "downloadable": True,
                "license_note": "Đề chính thức",
                "targets": [{"match": "to[aá]n", "category": ["Ôn thi THPT – Toán", "Đề thi THPT 2024"]}],
            },
            {"folder": "1. Khối 10 - Chương trình mới", "kind": "TOPIC"},
        ],
    }
)


def _sync(db, drive):
    store = MemoryRawStore()
    return db(lambda s: sync_drive(s, SOURCE, drive, get_bronze_storage(), store, get_storage())), store


def test_drive_sync_takes_chosen_folders_and_queues_ai_import_for_targets(db):
    drive = FakeDrive()
    stats, store = _sync(db, drive)
    assert stats == {
        "new": 4,
        "indexed": 0,
        "unchanged": 0,
        "skipped": 0,
        "failed": 0,
        "import_jobs": 1,
        "split_parts": 0,
    }
    docs = {d.title: d for d in db(lambda s: s.scalars(select(LibraryDocument)))}
    assert set(docs) == {"Đề Toán mã 101", "Đề Hóa học mã 201", "Chuyên đề hàm số", "all"}
    math = docs["Đề Toán mã 101"]
    assert (math.kind, math.status, math.downloadable) == (LibraryKind.EXAM, LibraryStatus.PUBLISHED, True)
    assert math.folder_path == [EXAMS, "Môn Toán"] and math.storage_key == "drive/demo/x-math.pdf"
    assert (
        docs["Chuyên đề hàm số"].status == LibraryStatus.PENDING_REVIEW
        and docs["Chuyên đề hàm số"].mime == "application/pdf"
    )
    job = db(lambda s: s.get(ImportJob, math.import_job_id))
    category = db(lambda s: s.get(Category, job.category_id))
    assert category.name == "Đề thi THPT 2024" and docs["Đề Hóa học mã 201"].import_job_id is None
    assert asyncio.run(get_bronze_storage().get(math.storage_key)) == b"%PDF-1.4 x-math"
    assert len(store.docs) == 4  # Bronze record of each file

    # Nothing changed on Drive: nothing downloaded again; an admin's decisions survive a later change.
    drive.downloads.clear()
    stats, _ = _sync(db, drive)
    assert stats["unchanged"] == 3 and drive.downloads == ["x-doc"]  # Google Docs have no checksum
    db(lambda s: s.execute(update(LibraryDocument).values(downloadable=False)))
    drive.tree["f-math"][0].md5 = "m3-new"
    stats, _ = _sync(db, drive)
    assert stats["new"] == 2 and db(lambda s: s.scalar(select(func.count()).select_from(ImportJob))) == 1
    assert not db(
        lambda s: s.scalar(select(LibraryDocument).where(LibraryDocument.source_file_id == "x-math"))
    ).downloadable


def _login(make_user, email, role=UserRole.STUDENT):
    make_user(email, role=role)
    client = TestClient(app)
    client.post("/login", data={"email": email, "password": "password123"})
    return client


@pytest.fixture
def library(db):
    _sync(db, FakeDrive())
    return {d.title: d.id for d in db(lambda s: s.scalars(select(LibraryDocument)))}


def _pro(db, email):
    db(lambda s: s.execute(update(User).where(User.email == email).values(pro_until=func.now() + timedelta(days=30))))








def test_drive_sync_stops_when_google_blocks_automated_downloads(db):
    from app.pipeline.adapters.drive import DriveBlocked

    class BlockedDrive(FakeDrive):
        async def download(self, file):
            self.downloads.append(file.id)
            raise DriveBlocked("sorry")

    drive = BlockedDrive()
    stats, _ = _sync(db, drive)
    assert stats["blocked"] == 1 and len(drive.downloads) == 1  # no hammering after the first refusal
    assert db(lambda s: s.scalar(select(func.count()).select_from(LibraryDocument))) == 0


BOOKS = DriveSource.model_validate(
    {
        "source_id": "demo",
        "name": "Demo",
        "folder_id": "root",
        "max_files": 1,
        "include": [
            {"folder": "8. KHO SÁCH CHƯƠNG TRÌNH MỚI", "kind": "BOOK", "index_only": True},
            {"folder": "9. FULL ĐỀ THI THPTQG2024 (BỘ GD&ĐT)", "kind": "EXAM", "status": "PUBLISHED"},
        ],
    }
)


