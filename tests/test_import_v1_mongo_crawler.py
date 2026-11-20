from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import text

from app.modules.taxonomy.public import validate_ltree_path
from scripts.import_v1_mongo_crawler import import_mongo_crawler_docs, parse_seed_label_taxonomy
from tests.conftest import SessionLocal


def _make_hoc247_html(qid: str, stem: str, options: list[str], correct_letter: str | None = "B") -> str:
    li_items = "\n".join(f"<li><span>{chr(65 + i)}.</span><span>{opt}</span></li>" for i, opt in enumerate(options))
    ans_html = f"<p>Đáp án đúng: {correct_letter}</p>" if correct_letter else ""
    return f"""
    <html>
      <head><title>Câu hỏi {qid}</title></head>
      <body>
        <div id="cauhoi">
          <li class="lch">
            <p>Câu hỏi: {stem}</p>
            <ul id="dstl{qid}">{li_items}</ul>
          </li>
        </div>
        <div id="answer_{qid}">
          {ans_html}
          <div class="loigiai"><p>Lời giải chi tiết cho câu {qid}.</p></div>
        </div>
      </body>
    </html>
    """


async def _seed_tenant_and_user(slug: str = "crawler-test") -> tuple[uuid.UUID, uuid.UUID]:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    async with SessionLocal() as session:
        await session.execute(
            text("INSERT INTO tenants (id, slug, name, status) VALUES (CAST(:id AS uuid), :slug, :name, 'ACTIVE')"),
            {"id": str(tid), "slug": slug, "name": "Crawler Test Tenant"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email_blind_index, pseudonym_handle, status) "
                "VALUES (CAST(:uid AS uuid), :bidx, 'Test Teacher', 'ACTIVE')"
            ),
            {"uid": str(uid), "bidx": f"idx-{slug}-{uid.hex[:8]}"},
        )
        await session.execute(text("SELECT set_config('app.current_tenant_id', :tid, true)"), {"tid": str(tid)})
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, status, roles) "
                "VALUES (CAST(:mid AS uuid), CAST(:tid AS uuid), CAST(:uid AS uuid), 'ACTIVE', ARRAY['TEACHER'])"
            ),
            {"mid": str(mid), "tid": str(tid), "uid": str(uid)},
        )
        await session.commit()
    return tid, uid


def test_parse_seed_label_taxonomy_handles_all_formats():
    s1 = parse_seed_label_taxonomy("Công nghệ 10 – Đề thi giữa học kì 1 (23 đề)", "hoc247")
    assert s1.subject_name == "Công nghệ 10"
    assert s1.topic_name == "Đề thi giữa học kì 1"
    assert s1.subject_code == "CONG_NGHE_10"
    assert s1.topic_code == "CONG_NGHE_10__DE_THI_GIUA_HOC_KI_1"
    validate_ltree_path(s1.topic_path)

    s2 = parse_seed_label_taxonomy("Ôn thi vào 10 – Vật lí – Điện - Điện từ học", "tuyensinh247")
    assert s2.subject_name == "Ôn thi vào 10 – Vật lí"
    assert s2.topic_name == "Điện - Điện từ học"
    assert s2.framework_tags == ("TUYEN_SINH_10",)
    validate_ltree_path(s2.topic_path)

    # Hoá học 11 (old tone mark) and Hóa học 11 (new tone mark) fold to identical ASCII token
    a = parse_seed_label_taxonomy("Hoá học 11 – Kết nối tri thức", "vietjack")
    b = parse_seed_label_taxonomy("Hóa học 11 – Kết nối tri thức", "loigiaihay")
    assert a.subject_code == b.subject_code == "HOA_HOC_11"
    assert a.topic_code == b.topic_code
    assert a.framework_tags == ("SGK_KNTT",)

    s_empty = parse_seed_label_taxonomy(None, "hoc247")
    assert s_empty.subject_name == "HOC247"
    validate_ltree_path(s_empty.topic_path)

    s_long = parse_seed_label_taxonomy(f"{'A' * 80} – {'B' * 80}", "vietjack")
    assert len(s_long.subject_code) <= 48
    assert len(s_long.topic_code) <= 120
    validate_ltree_path(s_long.topic_path)


def test_import_mongo_crawler_dry_run_and_error_isolation():
    async def _run() -> None:
        tid, uid = await _seed_tenant_and_user("crawler-dry")
        bad_over8_choices = _make_hoc247_html(
            "999", "Câu lỗi quá 8 đáp án", [f"Opt {i}" for i in range(10)], "A"
        )
        valid_doc = {
            "_id": "m1",
            "site_id": "hoc247",
            "url": "https://hoc247.net/hoi-dap/toan-11/ham-so-qid101.html",
            "title": "Hàm số",
            "seed_label": "Toán 11 – Kết nối tri thức",
            "html": _make_hoc247_html("101", "Giá trị của sin(0) là?", ["1", "0", "-1", "2"], "B"),
        }
        no_answer_doc = {
            "_id": "m2",
            "site_id": "hoc247",
            "url": "https://hoc247.net/hoi-dap/toan-11/ham-so-qid102.html",
            "title": "Không đáp án",
            "seed_label": "Toán 11 – Kết nối tri thức",
            "html": _make_hoc247_html("102", "Câu chưa có đáp án", ["A1", "B1", "C1", "D1"], None),
        }
        docs = [
            {
                "_id": "m0",
                "site_id": "hoc247",
                "url": "https://hoc247.net/hoi-dap/toan-11/bad-qid999.html",
                "title": "Bad",
                "seed_label": "Toán 11 – Kết nối tri thức",
                "html": bad_over8_choices,
            },
            valid_doc,
            no_answer_doc,
        ]

        report = await import_mongo_crawler_docs(
            session_factory=SessionLocal,
            mongo_docs=docs,
            target_tenant=str(tid),
            created_by=uid,
            sites=["hoc247"],
            dry_run=True,
        )
        assert report.docs_scanned == 3
        assert report.docs_parse_errors == 1
        assert report.docs_parsed == 2
        assert report.questions_ready == 1
        assert report.questions_created == 0
        assert report.questions_skipped == 1

        async with SessionLocal() as s:
            await s.execute(text("SELECT set_config('app.current_tenant_id', :tid, true)"), {"tid": str(tid)})
            cnt = await s.scalar(
                text("SELECT count(*) FROM questions WHERE tenant_id = CAST(:tid AS uuid)"),
                {"tid": str(tid)},
            )
            assert cnt == 0

    asyncio.run(_run())


def test_import_mongo_crawler_inserts_and_is_idempotent():
    async def _run() -> None:
        tid, uid = await _seed_tenant_and_user("crawler-live")
        docs = [
            {
                "_id": "d1",
                "site_id": "hoc247",
                "url": "https://hoc247.net/hoi-dap/vat-li-11/dao-dong-qid201.html",
                "title": "Dao động",
                "seed_label": "Vật lí 11 – Đề thi học kì 1 (15 đề)",
                "html": _make_hoc247_html(
                    "201",
                    "Chu kì T của con lắc đơn tỉ lệ thuận với?",
                    ["l", "căn bậc hai của l", "g", "m"],
                    "B",
                ),
            },
            {
                "_id": "d2",
                "site_id": "hoc247",
                "url": "https://hoc247.net/hoi-dap/vat-li-11/dao-dong-qid202.html",
                "title": "Tần số",
                "seed_label": "Vật lí 11 – Đề thi học kì 1 (15 đề)",
                "html": _make_hoc247_html("202", "Đơn vị của tần số góc là?", ["Hz", "rad/s", "m/s", "N"], "B"),
            },
        ]

        first = await import_mongo_crawler_docs(
            session_factory=SessionLocal,
            mongo_docs=docs,
            target_tenant=str(tid),
            created_by=uid,
            sites=["hoc247"],
            batch_size=1,
        )
        assert first.sources_created == 1
        assert first.taxonomy_subjects_created == 1
        assert first.taxonomy_topics_created == 1
        assert first.questions_created == 2
        assert first.questions_duplicates == 0
        assert first.questions_errors == 0

        async with SessionLocal() as s:
            await s.execute(text("SELECT set_config('app.current_tenant_id', :tid, true)"), {"tid": str(tid)})
            rows = (
                await s.execute(
                    text(
                        "SELECT publication_status, rights_status, primary_taxonomy_node_id "
                        "FROM questions WHERE tenant_id = CAST(:tid AS uuid)"
                    ),
                    {"tid": str(tid)},
                )
            ).fetchall()
            assert len(rows) == 2
            for pub, rights, tax_id in rows:
                assert pub == "DRAFT"
                assert rights == "PENDING_REVIEW"
                assert tax_id is not None

            src_cnt = await s.scalar(
                text(
                    "SELECT count(*) FROM sources "
                    "WHERE tenant_id = CAST(:tid AS uuid) AND source_type = 'WEB_CRAWLER'"
                ),
                {"tid": str(tid)},
            )
            assert src_cnt == 1

        # Re-run MUST be idempotent: skip both as duplicates, create 0 sources/taxonomy/questions
        second = await import_mongo_crawler_docs(
            session_factory=SessionLocal,
            mongo_docs=docs,
            target_tenant=str(tid),
            created_by=uid,
            sites=["hoc247"],
            batch_size=1,
        )
        assert second.sources_created == 0
        assert second.taxonomy_subjects_created == 0
        assert second.taxonomy_topics_created == 0
        assert second.questions_created == 0
        assert second.questions_duplicates == 2
        assert second.questions_errors == 0

    asyncio.run(_run())
