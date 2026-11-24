"""The content bank (/studio/content) and the per-Dạng backfill of the study material the Drive ingest stored."""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.modules.drive_sync.public import backfill_content_by_dang
from app.modules.taxonomy.public import create_taxonomy_node
from app.platform.auth_context import mint_hs256_token
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID, Tenant
from app.platform.tenancy import DbRole, tenant_transaction

BANK = "/api/v1/content"
THEORY = [{"block_order": 0, "block_type": "THEORY_SUMMARY", "payload_json": {"text": "Định luật $F = ma$"}}]


def run(coro):
    return asyncio.run(coro)


async def _scalar(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).scalar()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def world() -> dict:
    async def create():
        suffix = uuid.uuid4().hex[:8]
        async with SessionLocal() as session, session.begin():
            a, b = Tenant(slug=f"bank-a-{suffix}", name="A"), Tenant(slug=f"bank-b-{suffix}", name="B")
            session.add_all([a, b])
            await session.flush()
            users = {}
            for key in ("author", "admin", "user_b"):
                users[key] = (
                    await session.execute(
                        text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                        {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                    )
                ).scalar_one()
        root = f"k12.bank{suffix}"
        nodes = {}
        async with tenant_transaction(a.id, role=DbRole.APP_RW) as session:
            parent = None
            for key, code, kind in (
                ("subject", root, "SUBJECT"), ("chapter", f"{root}.c1", "TOPIC"), ("lesson", f"{root}.c1.b1", "TOPIC"),
                ("other", f"{root}.c2", "TOPIC"),
            ):  # fmt: skip
                node, _ = await create_taxonomy_node(
                    session, tenant_id=a.id, node_type=kind, code=code.replace(".", "_")[:64], name=key,
                    parent_id=None if key in ("subject",) else (nodes["subject"] if key in ("chapter", "other")
                                                               else nodes["chapter"]),
                    code_path=code,
                )  # fmt: skip
                nodes[key] = node.id
                parent = node
        del parent
        return {"a": a.id, "b": b.id, "suffix": suffix, "root": root, **users, **nodes}

    return run(create())


def _headers(tenant: uuid.UUID, user: uuid.UUID, roles: tuple[str, ...] = ("CONTENT_AUTHOR",)) -> dict[str, str]:
    token = mint_hs256_token(
        secret=get_settings().secret_key, user_id=user, tenant_id=tenant, membership_id=uuid.uuid4(), roles=roles,
        issued_at=int(time.time()),
    )  # fmt: skip
    return {"Authorization": f"Bearer {token}"}


def _create(client, world, slug, *, title="Bài 1", node=None, content_type="LESSON", who="a", user="author"):
    body = {
        "content_type": content_type, "slug": slug, "title": title, "blocks": THEORY,
        "summary_md": f"Tóm tắt {title}", **({"primary_taxonomy_node_id": str(node)} if node else {}),
    }  # fmt: skip
    made = client.post(BANK, headers=_headers(world[who], world[user]), json=body)
    assert made.status_code == 201, made.text
    return made.json()["item"]["id"]


def test_the_bank_lists_filters_and_pages_the_tenants_material(client, world):
    s = world["suffix"]
    lesson = _create(client, world, f"hypebol-{s}", title="Hypebol", node=world["lesson"])
    _create(client, world, f"tai-lieu-{s}", title="Chuyên đề", node=world["other"], content_type="DOCUMENT")
    _create(client, world, f"rieng-b-{s}", title="Hypebol của B", who="b", user="user_b")
    author = _headers(world["a"], world["author"])

    mine = client.get(BANK, headers=author, params={"q": s, "limit": 200}).json()
    assert {i["item"]["slug"] for i in mine["items"]} == {f"hypebol-{s}", f"tai-lieu-{s}"}, "never another school's"
    first = next(i for i in mine["items"] if i["item"]["id"] == lesson)
    assert first["version_no"] == 1 and first["block_count"] == 1 and first["status"] == "DRAFT"
    preview = first["blocks_preview"][0]
    assert preview == {"block_order": 0, "block_type": "THEORY_SUMMARY", "text": "Định luật $F = ma$"}
    assert first["taxonomy_code_path"] == f"{world['root']}.c1.b1"

    def slugs(**params):
        got = client.get(BANK, headers=author, params={"q": s, **params})
        assert got.status_code == 200, got.text
        return {i["item"]["slug"] for i in got.json()["items"]}

    # a topic filter takes the whole branch: the chapter (by id or by code path) holds the lesson's item
    assert slugs(primary_taxonomy_node_id=str(world["chapter"])) == {f"hypebol-{s}"}
    assert slugs(taxonomy_code_prefix=world["root"]) == {f"hypebol-{s}", f"tai-lieu-{s}"}
    assert slugs(content_type="DOCUMENT") == {f"tai-lieu-{s}"}
    assert slugs(verification_status="VERIFIED") == set()
    assert slugs(publication_status="DRAFT") == {f"hypebol-{s}", f"tai-lieu-{s}"}
    assert slugs(q=f"tai-lieu-{s}") == {f"tai-lieu-{s}"}  # the slug
    assert client.get(BANK, headers=author, params={"q": "Tóm tắt Chuyên đề", "limit": 200}).status_code == 200

    page = client.get(BANK, headers=author, params={"q": s, "limit": 1}).json()
    assert page["has_more"] and page["next_cursor"]
    rest = client.get(BANK, headers=author, params={"q": s, "limit": 1, "cursor": page["next_cursor"]}).json()
    assert {page["items"][0]["item"]["id"], rest["items"][0]["item"]["id"]} == {i["item"]["id"] for i in mine["items"]}

    stats = client.get(f"{BANK}/stats", headers=author).json()
    by_node = {(c["taxonomy_node_id"], c["content_type"]): c["available"] for c in stats}
    assert by_node[(str(world["lesson"]), "LESSON")] == 1 and by_node[(str(world["other"]), "DOCUMENT")] == 1

    assert client.get(BANK, headers=_headers(world["a"], world["author"], ("STUDENT",))).status_code == 403
    assert client.get(f"{BANK}/published").status_code == 200, "the public listing is still reached"


def test_detail_versions_edit_in_place_and_approve_and_publish(client, world):
    s = world["suffix"]
    item_id = _create(client, world, f"chi-tiet-{s}", node=world["lesson"])
    author, admin = _headers(world["a"], world["author"]), _headers(world["a"], world["admin"], ("TENANT_ADMIN",))

    detail = client.get(f"{BANK}/{item_id}", headers=author).json()
    assert [v["version_no"] for v in detail["versions"]] == [1] and detail["can_edit"]
    draft_id = detail["shown_version"]["id"]
    edited = client.patch(
        f"/api/v1/content-versions/{draft_id}", headers=author,
        json={"title": "Bài 1 (sửa)", "blocks": [*THEORY, {"block_order": 1, "block_type": "WORKED_EXAMPLE",
              "payload_json": {"heading": "Ví dụ 1", "text": "Tính $1+1$.", "solution_md": "Bằng $2$."}}]},
    )  # fmt: skip
    assert edited.status_code == 200, edited.text
    assert edited.json()["title"] == "Bài 1 (sửa)" and len(edited.json()["blocks"]) == 2

    assert client.post(f"{BANK}/{item_id}/approve-and-publish", headers=author, json={}).status_code == 403
    done = client.post(f"{BANK}/{item_id}/approve-and-publish", headers=admin, json={"rights_status": "OWNED"})
    assert done.status_code == 200, done.text
    item = done.json()["item"]
    assert (item["verification_status"], item["rights_status"], item["publication_status"]) == (
        "VERIFIED", "OWNED", "PUBLISHED"
    )  # fmt: skip
    assert done.json()["published_version_id"] == draft_id
    approvals = run(_scalar(
        "SELECT count(*) FROM review_decisions d JOIN review_tasks t ON t.id = d.review_task_id "
        "WHERE t.entity_type = 'CONTENT_VERSION' AND t.entity_id = :v AND d.decision = 'APPROVE'", v=draft_id,
    ))  # fmt: skip
    assert approvals == 1, "the approval is in the A09 review log"

    # a published version is frozen: edit refused, fork a v2 draft and edit that one
    frozen = client.patch(f"/api/v1/content-versions/{draft_id}", headers=author, json={"blocks": THEORY})
    assert frozen.status_code == 409
    fork = client.post(f"{BANK}/{item_id}/versions", headers=author, json={})
    assert fork.status_code == 201 and fork.json()["version_no"] == 2
    detail = client.get(f"{BANK}/{item_id}", headers=author).json()
    assert [(v["version_no"], v["is_immutable"]) for v in detail["versions"]] == [(1, True), (2, False)]
    assert detail["shown_version"]["version_no"] == 2
    old = client.get(f"{BANK}/{item_id}", headers=author, params={"version_id": draft_id}).json()
    assert old["shown_version"]["blocks"][1]["payload_json"]["solution_md"] == "Bằng $2$."

    assert client.get(f"{BANK}/{item_id}", headers=_headers(world["b"], world["user_b"])).status_code == 404
    other = _headers(world["b"], world["user_b"], ("TENANT_ADMIN",))
    assert client.post(f"{BANK}/{item_id}/approve-and-publish", headers=other, json={}).status_code == 404


def test_a_version_the_block_studio_rejects_leaves_the_item_unapproved(client, world):
    s = world["suffix"]
    bad = [{"block_order": 0, "block_type": "FORMULA_BOX", "payload_json": {"latex": "$$\\frac{1}{$$"}}]
    made = client.post(
        BANK, headers=_headers(world["a"], world["author"]),
        json={"content_type": "LESSON", "slug": f"loi-{s}", "title": "Lỗi", "blocks": bad},
    )  # fmt: skip
    item_id = made.json()["item"]["id"]
    admin = _headers(world["a"], world["admin"], ("ADMIN",))
    refused = client.post(f"{BANK}/{item_id}/approve-and-publish", headers=admin, json={})
    assert refused.status_code in (409, 422), refused.text
    state = client.get(f"{BANK}/{item_id}", headers=admin).json()["item"]
    assert (state["verification_status"], state["publication_status"]) == ("UNCHECKED", "DRAFT"), "all or nothing"


GUIDE = """A. TÓM TẮT LÝ THUYẾT
Hypebol là tập hợp các điểm M thỏa mãn |MF1 - MF2| = 2a.
Dạng 1: Xác định các yếu tố
Phương pháp giải:
Đưa về dạng chính tắc rồi đọc a, b.
Ví dụ 1: Tìm tiêu cự của hypebol.
Lời giải: Ta có $2c = 10$.
Dạng 2: Viết phương trình chính tắc
Phương pháp giải:
Dùng $c^2 = a^2 + b^2$.
"""


def test_the_backfill_moves_each_dang_onto_its_skill_node_once(world):
    async def seed() -> tuple[uuid.UUID, uuid.UUID]:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as sys_session:
            root = f"k12.bf{world['suffix']}"
            subject, _ = await create_taxonomy_node(
                sys_session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, node_type="SUBJECT", code=f"bf{world['suffix']}",
                name="Môn thử", visibility_scope="SYSTEM_PUBLIC", code_path=root,
            )  # fmt: skip
            lesson, _ = await create_taxonomy_node(
                sys_session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, node_type="TOPIC", code=f"bf{world['suffix']}_b1",
                name="Bài 1 Hypebol", visibility_scope="SYSTEM_PUBLIC", parent_id=subject.id, code_path=f"{root}.b1",
            )  # fmt: skip
            d2, _ = await create_taxonomy_node(
                sys_session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, node_type="SKILL", code=f"bf{world['suffix']}_b1_d2",
                name="Dạng 2: Viết phương trình chính tắc của hypebol", visibility_scope="SYSTEM_PUBLIC",
                parent_id=lesson.id, code_path=f"{root}.b1.d2",
            )  # fmt: skip
        from app.modules.content.public import ContentBlockDraft, ContentBlockType, create_content_item

        async with tenant_transaction(world["a"], role=DbRole.APP_RW) as session:
            item, _ = await create_content_item(
                session, tenant_id=world["a"], created_by=world["author"], content_type="LESSON",
                slug=f"gdrive-hypebol-{world['suffix']}", title="Hypebol", primary_taxonomy_node_id=lesson.id,
                blocks=(ContentBlockDraft(0, ContentBlockType.THEORY_SUMMARY,
                        {"text": GUIDE, "source": {"drive_file_id": "f-1"}}),),
            )  # fmt: skip
        return item.id, d2.id

    item_id, d2_id = run(seed())
    dry = run(backfill_content_by_dang(world["a"], created_by=world["author"], dry_run=True))
    assert dry.eligible == 1 and dry.dang_items_created == 2
    report = run(backfill_content_by_dang(world["a"], created_by=world["author"]))
    assert (report.edited_in_place, report.dang_items_created) == (1, 2), report

    async def dangs():
        async with tenant_transaction(world["a"], role=DbRole.APP_RW) as session:
            rows = await session.execute(
                text(
                    "SELECT c.slug, CAST(t.code_path AS text) AS path, t.node_type, v.blocks_json "
                    "FROM content_items c JOIN taxonomy_nodes t ON t.id = c.primary_taxonomy_node_id "
                    "JOIN content_versions v ON v.content_item_id = c.id WHERE c.slug LIKE :p ORDER BY c.slug"
                ),
                {"p": f"gdrive-hypebol-{world['suffix']}%"},
            )
            return [dict(r._mapping) for r in rows]

    rows = run(dangs())
    by_slug = {r["slug"]: r for r in rows}
    base = f"gdrive-hypebol-{world['suffix']}"
    assert by_slug[f"{base}-d1"]["node_type"] == "SKILL" and by_slug[f"{base}-d1"]["path"].endswith(".b1.d1")
    assert by_slug[f"{base}-d2"]["path"].endswith(".b1.d2"), "matched by title to the existing d2"
    d1_blocks = by_slug[f"{base}-d1"]["blocks_json"]
    assert [b["block_type"] for b in d1_blocks] == ["METHOD_STEPS", "WORKED_EXAMPLE"]
    assert d1_blocks[1]["payload_json"]["solution_md"] == "Ta có $2c = 10$."
    assert [b["block_type"] for b in by_slug[base]["blocks_json"]] == ["THEORY_SUMMARY"]
    assert "Dạng 1" not in by_slug[base]["blocks_json"][0]["payload_json"]["text"]
    del d2_id, item_id

    again = run(backfill_content_by_dang(world["a"], created_by=world["author"]))
    # the second run finds the lesson without its Dạng any more and the Dạng items already cut: it writes nothing
    assert (again.edited_in_place, again.forked, again.dang_items_created) == (0, 0, 0)
    assert again.eligible == 3 and again.unchanged == 3


def test_an_item_moves_to_another_topic_of_its_tenant_only(client, world):
    item_id = _create(client, world, f"chuyen-{world['suffix']}", node=world["lesson"])
    author = _headers(world["a"], world["author"])
    target = {"primary_taxonomy_node_id": str(world["other"])}
    moved = client.patch(f"{BANK}/{item_id}/topic", headers=author, json=target)
    assert moved.status_code == 200 and moved.json()["primary_taxonomy_node_id"] == str(world["other"])
    stranger = _headers(world["b"], world["user_b"])
    refused = client.patch(f"{BANK}/{item_id}/topic", headers=stranger, json={"primary_taxonomy_node_id": None})
    assert refused.status_code == 404
