"""The public SEO reads (no sign-in), on real PostgreSQL rows with RLS:

* `GET /api/v1/content/by-slug/{slug}`: a visitor with no credential at all reads the system tenant's PUBLISHED,
  SYSTEM_PUBLIC, FREE lessons (cacheable). A draft, a private item, another school's item and a paid lesson are all
  the same 404 for a visitor. Any credential that is wrong (bad signature, expired, malformed, a stale cookie) is a
  401: it is never quietly treated as a visitor. A signed-in reader is served as before;
* `GET /api/v1/questions/published` and `/published/{id}`: the same filter for the list and the detail, no answer,
  no rationale, no author, never read from the database; "published" is not parsed as a question id; a cursor that is
  forged, altered or from another route is a 422. A cluster question comes with its `stimulus` (null otherwise);
* `GET /api/v1/questions/published/{id}/assets/{asset_id}`: the image of a public free question, for a visitor, and
  only an image that question's own public answer refers to; the authenticated `/api/v1/assets/*` stay closed;
* `GET /api/v1/curriculum/public/tree`: the published SGK frameworks for a visitor, in the shape the Next.js pages
  read (`grade_level` a number), nothing internal;
* `scripts/promote_public_seo_and_pilot.py`: the quality bar and the equal share of the pilot bank, the refusal of
  material that is not H2Edu's own, a dry run that writes nothing, and the two modes applied for real;
* `scripts/generate_k12_study_lessons.py --publish-owned`: opt-in, with an audit reason; only offline lessons whose
  every source is OWNED, VERIFIED and FREE are published (and then reach `/content/published`), the others stay DRAFT.
"""

from __future__ import annotations

import asyncio
import io
import json
import random
import time
import uuid

import pytest
from PIL import Image
from sqlalchemy import event, text

from app.config import get_settings
from app.db import engine
from app.platform.auth_context import mint_hs256_token
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction
from scripts import generate_k12_study_lessons as lessons
from scripts import promote_public_seo_and_pilot as promote
from tests.test_content_db import _headers, world  # noqa: F401  (fixture)
from tests.test_question_bank_api_db import _insert_question

SYSTEM = SYSTEM_PUBLIC_TENANT_ID
ANSWER_WORDS = ("answer_schema", "rationale", "correct_option", '"statements"', "SECRET-RUBRIC", "SECRET-STEM")
INTERNAL_WORDS = ("created_by", "approved_by", "content_hash", "structural_hash", "tenant_id", "verification_status")


def run(coro):
    return asyncio.run(coro)


async def _content(tenant: uuid.UUID, slug: str, *, publication="PUBLISHED", scope="SYSTEM_PUBLIC", tier="FREE"):
    item_id, version_id = uuid.uuid4(), uuid.uuid4()
    published = publication == "PUBLISHED"
    async with tenant_transaction(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO content_items (id, tenant_id, content_type, slug, visibility_scope, publication_status, "
                "rights_status, verification_status, access_tier, current_version_id) "
                "VALUES (:i, :t, 'LESSON', :s, :sc, :p, 'OWNED', 'VERIFIED', :tier, :cv)"
            ),
            {"i": item_id, "t": tenant, "s": slug, "sc": scope, "p": publication, "tier": tier,
             "cv": version_id if published else None},
        )  # fmt: skip
        blocks = [{"block_order": 0, "block_type": "THEORY_SUMMARY", "payload_json": {"text": f"Nội dung {slug}"}}]
        await session.execute(
            text(
                "INSERT INTO content_versions (id, tenant_id, content_item_id, version_no, title, blocks_json, status) "
                "VALUES (:v, :t, :i, 1, :title, CAST(:b AS jsonb), :st)"
            ),
            {"v": version_id, "t": tenant, "i": item_id, "title": f"Bài {slug}", "b": json.dumps(blocks),
             "st": "PUBLISHED" if published else "DRAFT"},
        )  # fmt: skip
    return item_id


async def _set_tier(tenant: uuid.UUID, question_id: uuid.UUID, tier: str) -> None:
    async with tenant_transaction(tenant) as session:
        await session.execute(
            text("UPDATE questions SET access_tier = :tier WHERE id = :q"), {"tier": tier, "q": question_id}
        )


def _bearer(world, who="a", **overrides) -> dict[str, str]:  # noqa: F811
    claims = {
        "secret": get_settings().secret_key, "user_id": world[f"user_{who}"], "tenant_id": world[who],
        "membership_id": uuid.uuid4(), "roles": ("LEARNER",), "issued_at": int(time.time()),
    }  # fmt: skip
    return {"Authorization": f"Bearer {mint_hs256_token(**{**claims, **overrides})}"}


# --- content by slug ------------------------------------------------------------------------------------------------


def test_a_visitor_reads_a_published_free_system_lesson(client, world):  # noqa: F811
    slug = f"seo-ok-{uuid.uuid4().hex[:8]}"
    item_id = run(_content(SYSTEM, slug))
    response = client.get(f"/api/v1/content/by-slug/{slug}")  # no credential of any kind
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["item"]["id"] == str(item_id) and body["item"]["slug"] == slug
    assert body["version"]["title"] == f"Bài {slug}" and body["has_pdf"] is False
    assert response.headers["cache-control"] == "public, max-age=300"
    assert "Authorization" in response.headers["vary"] and "Cookie" in response.headers["vary"]


def test_a_visitor_gets_a_404_for_everything_that_is_not_public_free_and_published(client, world):  # noqa: F811
    tag = uuid.uuid4().hex[:8]
    cases = {
        "draft": dict(tenant=SYSTEM, publication="DRAFT"),
        "system-private": dict(tenant=SYSTEM, scope="TENANT_PRIVATE"),
        "school-private": dict(tenant=world["a"], scope="TENANT_PRIVATE"),
        "paid": dict(tenant=SYSTEM, tier="STUDENT_PRO"),
    }
    slugs = {}
    for label, spec in cases.items():
        slugs[label] = f"seo-{label}-{tag}"
        run(_content(spec.pop("tenant"), slugs[label], **spec))
    for label, slug in slugs.items():
        refused = client.get(f"/api/v1/content/by-slug/{slug}")
        assert refused.status_code == 404, (label, refused.text)
        assert "public" not in refused.headers.get("cache-control", ""), "a 404 is never cached for everyone"
    assert client.get(f"/api/v1/content/by-slug/no-such-lesson-{tag}").status_code == 404

    # a signed-in reader is served exactly as before: their own school's private item, and the paid system one
    as_a, as_b = _headers(world["a"], world["user_a"]), _headers(world["b"], world["user_b"])
    mine = client.get(f"/api/v1/content/by-slug/{slugs['school-private']}", headers=as_a)
    assert mine.status_code == 200 and "public" not in mine.headers.get("cache-control", "")
    paid = client.get(f"/api/v1/content/by-slug/{slugs['paid']}", headers=as_a)
    assert paid.status_code == 200, "signed in: unchanged"
    other = client.get(f"/api/v1/content/by-slug/{slugs['school-private']}", headers=as_b)
    assert other.status_code == 404, "another school never sees it"


def test_a_wrong_credential_is_a_401_never_a_visitor(client, world):  # noqa: F811
    slug = f"seo-auth-{uuid.uuid4().hex[:8]}"
    run(_content(SYSTEM, slug))  # a public lesson: a visitor would get 200, a bad credential must not
    url = f"/api/v1/content/by-slug/{slug}"
    assert client.get(url).status_code == 200
    forged = {"Authorization": "Bearer not.a.token"}
    wrong_secret = _bearer(world, secret="x" * 40)
    expired = _bearer(world, issued_at=int(time.time()) - 10 * 86_400)
    malformed = {"Authorization": "Basic dXNlcjpwYXNz"}
    refused = {"forged": forged, "wrong secret": wrong_secret, "expired": expired, "basic": malformed}
    for label, headers in refused.items():
        response = client.get(url, headers=headers)
        assert response.status_code == 401, (label, response.status_code, response.text)
        assert "public" not in response.headers.get("cache-control", "")
    assert client.get(url, headers=_bearer(world)).status_code == 200, "a good token still works"
    client.cookies.set("ulp_access_token", "stale-or-forged")  # a session cookie is a credential too
    try:
        assert client.get(url).status_code == 401
    finally:
        client.cookies.clear()
    assert client.get(url).status_code == 200


# --- questions ------------------------------------------------------------------------------------------------------


@pytest.fixture
def bank(world):  # noqa: F811
    """System questions of every kind, tagged so a test finds its own among the others of the database."""
    tag = uuid.uuid4().hex[:8].upper()
    made = {"tag": tag}
    for n in range(3):
        made[f"public{n}"] = run(
            _insert_question(SYSTEM, f"SEO-{tag}-PUB{n}", scope="SYSTEM_PUBLIC", publish=True, stem=f"SECRET-STEM-{n}")
        )
    made["draft"] = run(_insert_question(SYSTEM, f"SEO-{tag}-DRAFT", scope="SYSTEM_PUBLIC", publish=False))
    made["system_private"] = run(_insert_question(SYSTEM, f"SEO-{tag}-SPRIV", scope="TENANT_PRIVATE", publish=True))
    made["school_private"] = run(
        _insert_question(world["a"], f"SEO-{tag}-SCHOOL", scope="TENANT_PRIVATE", publish=True)
    )
    made["paid"] = run(_insert_question(SYSTEM, f"SEO-{tag}-PAID", scope="SYSTEM_PUBLIC", publish=True))
    run(_set_tier(SYSTEM, made["paid"], "STUDENT_PRO"))
    return made


def _walk(client, page_size: int, tag: str) -> list[dict]:
    items, cursor = [], None
    for _ in range(500):
        params = {"limit": page_size, **({"cursor": cursor} if cursor else {})}
        page = client.get("/api/v1/questions/published", params=params)
        assert page.status_code == 200, page.text
        body = page.json()
        items += body["items"]
        cursor = body["next_cursor"]
        if not body["has_more"]:
            assert cursor is None
            return [i for i in items if tag in i["stable_code"]]
    raise AssertionError("the listing never ended")


def test_the_public_list_shows_only_published_free_system_questions(client, bank):
    first = client.get("/api/v1/questions/published")  # not "published" read as a UUID: no 422
    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "public, max-age=300"
    assert set(first.json()) == {"items", "next_cursor", "has_more", "limit"}

    mine = _walk(client, 2, bank["tag"])
    assert {i["stable_code"].rsplit("-", 1)[1] for i in mine} == {"PUB0", "PUB1", "PUB2"}, mine
    listed_keys = {"id", "stable_code", "item_type", "difficulty_level", "created_at", "stem_excerpt",
                   "primary_taxonomy_node_id", "curriculum_node_id"}  # fmt: skip
    assert all(set(i) == listed_keys for i in mine)
    assert {i["stem_excerpt"] for i in mine} == {"SECRET-STEM-0", "SECRET-STEM-1", "SECRET-STEM-2"}, "the stem only"
    ids = [uuid.UUID(i["id"]) for i in mine]
    assert ids == sorted(ids), "ascending id across the pages"
    assert len(_walk(client, 500, bank["tag"])) == 3, "one big page and many small ones agree"
    assert client.get("/api/v1/questions/published", params={"limit": 0}).status_code == 422
    assert client.get("/api/v1/questions/published", params={"limit": 501}).status_code == 422


def test_the_public_detail_has_the_stem_and_options_and_never_an_answer(client, bank):
    qid = bank["public1"]
    response = client.get(f"/api/v1/questions/published/{qid}")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "public, max-age=300"
    body = response.json()
    assert set(body) == {"question", "shown_version", "stimulus", "correct_answer", "solution_summary"}
    assert body["stimulus"] is None
    # an essay's rubric is how a teacher grades, not an answer: nothing of it is public (no key, no solution steps)
    assert body["correct_answer"] is None and body["solution_summary"] is None
    assert body["question"]["id"] == str(qid) and body["question"]["stable_code"] == f"SEO-{bank['tag']}-PUB1"
    assert body["shown_version"]["stem"]["text"] == "SECRET-STEM-1", "the stem is the point of the page"
    assert body["shown_version"]["version_no"] == 1 and body["shown_version"]["options"] == []
    # the answer of this question is "SECRET-RUBRIC" in the database: not a word of it, nor of who made it
    raw = response.text.replace("SECRET-STEM-1", "")
    for word in (*ANSWER_WORDS[:5], *INTERNAL_WORDS):
        assert word not in raw, word


def test_a_visitor_gets_a_404_for_a_question_that_is_not_public_free_and_published(client, bank):
    for label in ("draft", "system_private", "school_private", "paid"):
        refused = client.get(f"/api/v1/questions/published/{bank[label]}")
        assert refused.status_code == 404, (label, refused.text)
        assert "public" not in refused.headers.get("cache-control", "")
    assert client.get(f"/api/v1/questions/published/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/v1/questions/published/not-a-uuid").status_code == 422
    listed = {i["stable_code"].rsplit("-", 1)[1] for i in _walk(client, 500, bank["tag"])}
    assert not listed & {"DRAFT", "SPRIV", "SCHOOL", "PAID"}, "the list and the detail apply the same filter"


def test_the_public_list_never_touches_the_answer_table(client, bank):
    def spied(url: str) -> tuple[list[str], str]:
        statements: list[str] = []

        def spy(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            statements.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", spy)
        try:
            response = client.get(url)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", spy)
        assert response.status_code == 200, response.text
        return statements, response.text

    listed, listed_body = spied("/api/v1/questions/published?limit=50")
    assert any("FROM questions" in s for s in listed), "the spy saw the queries"
    assert not [s for s in listed if "question_version_answers" in s], "the list reads no answer"
    # the detail reads the system version's answer (the SEO answer of a FREE question), and shows whitelisted
    # fields only: an essay's rubric is never one of them
    detail, detail_body = spied(f"/api/v1/questions/published/{bank['public0']}")
    assert [s for s in detail if "question_version_answers" in s]
    for body in (listed_body, detail_body):
        for word in ANSWER_WORDS[:5]:
            assert word not in body, word


def test_a_forged_altered_or_foreign_cursor_is_a_422(client, bank):
    page = client.get("/api/v1/questions/published", params={"limit": 1})
    cursor = page.json()["next_cursor"]
    assert cursor, "more than one public question: there is a cursor to attack"
    assert client.get("/api/v1/questions/published", params={"limit": 1, "cursor": cursor}).status_code == 200
    body, _, signature = cursor.partition(".")
    swapped = f"{body}.{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"
    others = client.get("/api/v1/content/published", params={"limit": 1}).json()["next_cursor"]
    forged = {"garbage": "abc.def", "altered": swapped, "no dot": "x" * 40, "empty-ish": "."}
    if others:
        forged["from /content/published"] = others
    for label, value in forged.items():
        refused = client.get("/api/v1/questions/published", params={"limit": 1, "cursor": value})
        assert refused.status_code == 422, (label, refused.status_code, refused.text)
        assert refused.json()["error_code"] == "VALIDATION_ERROR"


# --- helpers for the stimulus, the images and the lessons -----------------------------------------------------------


async def _question(
    tenant: uuid.UUID, code: str, *, item_type="SINGLE_CHOICE", scope="SYSTEM_PUBLIC", publish=True, tier="FREE",
    rights="OWNED", verification="VERIFIED", stem="Câu hỏi có hình", media=(), stimulus=None, topic=None,
    solution="SECRET-RATIONALE", options=None, answer=None, needs_review=False,
) -> uuid.UUID:  # fmt: skip
    """A question with its version and its (secret) answer by SQL; `media` = asset ids in the stem, `stimulus` =
    {"stimulus_type", "body"}, `topic` = a taxonomy node id."""
    qid, vid, sid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4() if stimulus else None
    digest = f"{abs(hash(code)):064x}"[:64]
    stem_json = {"text": f"{stem} {code}"}
    if media:
        stem_json["media"] = [{"type": "image", "asset_id": str(a), "alt": f"Hình {n}"} for n, a in enumerate(media, 1)]
    if options is None:
        options = [{"key": k, "text": f"Phương án {k}"} for k in "ABCD"] if item_type == "SINGLE_CHOICE" else []
    async with tenant_transaction(tenant) as session:
        if stimulus:
            await session.execute(
                text(
                    "INSERT INTO question_stimuli (id, tenant_id, stimulus_type, body_json) "
                    "VALUES (:i, :t, :ty, CAST(:b AS jsonb))"
                ),
                {"i": sid, "t": tenant, "ty": stimulus["stimulus_type"], "b": json.dumps(stimulus["body"])},
            )
        await session.execute(
            text(
                "INSERT INTO questions (id, tenant_id, visibility_scope, stable_code, item_type, difficulty_level, "
                "verification_status, rights_status, access_tier, primary_taxonomy_node_id) "
                "VALUES (:q, :t, :sc, :c, :it, 'TH', :ver, :r, :tier, :topic)"
            ),
            {"q": qid, "t": tenant, "sc": scope, "c": code, "it": item_type, "ver": verification, "r": rights,
             "tier": tier, "topic": topic},
        )  # fmt: skip
        await session.execute(
            text(
                "INSERT INTO question_versions (id, tenant_id, visibility_scope, question_id, version_no, "
                "stimulus_id, stem_json, options_json, content_hash, structural_hash) VALUES (:v, :t, :sc, :q, 1, "
                ":sid, CAST(:stem AS jsonb), CAST(:opts AS jsonb), :h, :h)"
            ),
            {"v": vid, "t": tenant, "sc": scope, "q": qid, "sid": sid, "stem": json.dumps(stem_json),
             "opts": json.dumps(options), "h": digest},
        )  # fmt: skip
        await session.execute(
            text(
                "INSERT INTO question_version_answers (question_version_id, tenant_id, answer_schema, rationale_json) "
                "VALUES (:v, :t, CAST(:a AS jsonb), CAST(:r AS jsonb))"
            ),
            {"v": vid, "t": tenant, "a": json.dumps(answer or {"correct_option": "B"}),
             "r": json.dumps({"solution_steps": solution, "needs_review": needs_review})},
        )  # fmt: skip
        if publish:
            await session.execute(
                text("UPDATE questions SET publication_status = 'PUBLISHED', current_version_id = :v WHERE id = :q"),
                {"v": vid, "q": qid},
            )
    return qid


async def _png_asset(tenant: uuid.UUID = SYSTEM) -> tuple[uuid.UUID, bytes]:
    """A stored, tenant-private figure asset (as the pipeline stores them) and its bytes; a colour of its own, so two
    calls are two assets."""
    from app.modules.questions.public import store_figure_assets

    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), tuple(random.randrange(256) for _ in range(3))).save(buffer, "PNG")
    png = buffer.getvalue()
    async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
        (asset_id,) = await store_figure_assets(session, tenant_id=tenant, pngs=[png])
    return asset_id, png


# --- the stimulus -----------------------------------------------------------------------------------------------------


def test_a_cluster_question_comes_with_its_stimulus_and_a_plain_one_has_none(client, world, bank):  # noqa: F811
    tag = uuid.uuid4().hex[:8].upper()
    passage = {
        "text": "Đọc đoạn văn sau và trả lời các câu hỏi.",
        "answer": "SECRET-LEAK-1",  # an author's slip: a key in a shared context must never reach a visitor
        "sections": [{"title": "Phần 1", "correct_option": "SECRET-LEAK-2", "keep": "giữ"}],
    }
    group = run(_question(SYSTEM, f"STIM-{tag}", item_type="GROUP_STEM",
                          stimulus={"stimulus_type": "READING_PASSAGE", "body": passage}))  # fmt: skip
    response = client.get(f"/api/v1/questions/published/{group}")
    assert response.status_code == 200, response.text
    body = response.json()
    stimulus = body["stimulus"]
    assert set(stimulus) == {"id", "stimulus_type", "body"}, "no tenant, no author"
    assert stimulus["stimulus_type"] == "READING_PASSAGE" and body["shown_version"]["stimulus_id"] == stimulus["id"]
    assert stimulus["body"] == {"text": passage["text"], "sections": [{"title": "Phần 1", "keep": "giữ"}]}
    for word in ("SECRET-LEAK", "tenant_id", "created_by"):
        assert word not in response.text, word
    # the solution steps of a FREE system question are its SEO solution: in that field, and nowhere else
    assert body["solution_summary"] == "SECRET-RATIONALE" and response.text.count("SECRET-RATIONALE") == 1

    plain = client.get(f"/api/v1/questions/published/{bank['public0']}").json()  # noqa: F811
    assert plain["stimulus"] is None and plain["shown_version"]["stimulus_id"] is None

    paid = run(_question(SYSTEM, f"STIMPAID-{tag}", item_type="GROUP_STEM", tier="STUDENT_PRO",
                         stimulus={"stimulus_type": "READING_PASSAGE", "body": {"text": "Trả phí"}}))  # fmt: skip
    assert client.get(f"/api/v1/questions/published/{paid}").status_code == 404, "a paid stimulus is not given away"


# --- the images ---------------------------------------------------------------------------------------------------


def test_a_public_question_image_is_served_to_a_visitor_and_only_that_image(client, world):  # noqa: F811
    tag = uuid.uuid4().hex[:8].upper()
    (fig, png), (other_fig, other_png), (shared_fig, shared_png) = (run(_png_asset()) for _ in range(3))
    ok = run(_question(SYSTEM, f"IMG-{tag}-OK", media=[fig]))
    other = run(_question(SYSTEM, f"IMG-{tag}-OTHER", media=[other_fig]))
    cluster = run(_question(
        SYSTEM, f"IMG-{tag}-CLUSTER", item_type="GROUP_STEM",
        stimulus={
            "stimulus_type": "SHARED_FIGURE",
            "body": {"media": [{"type": "image", "asset_id": str(shared_fig)}]},
        },
    ))  # fmt: skip
    # the same picture attached to questions a visitor must not see through
    hidden = {
        "draft": run(_question(SYSTEM, f"IMG-{tag}-DRAFT", publish=False, media=[fig])),
        "paid": run(_question(SYSTEM, f"IMG-{tag}-PAID", tier="STUDENT_PRO", media=[fig])),
        "system private": run(_question(SYSTEM, f"IMG-{tag}-SPRIV", scope="TENANT_PRIVATE", media=[fig])),
        "school private": run(_question(world["a"], f"IMG-{tag}-SCH", scope="TENANT_PRIVATE", media=[fig])),
    }

    def asset_url(question, asset):
        return f"/api/v1/questions/published/{question}/assets/{asset}"

    served = client.get(asset_url(ok, fig))  # no credential of any kind
    assert served.status_code == 200, served.text
    assert served.content == png and served.headers["content-type"] == "image/png"
    assert served.headers["cache-control"] == "public, max-age=3600"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert client.get(asset_url(other, other_fig)).content == other_png

    assert client.get(asset_url(cluster, shared_fig)).content == shared_png, "an image of the stimulus is public too"
    for label, (question, asset) in {
        "another question's image": (ok, other_fig),
        "the image of the other question": (other, fig),
        "a stimulus image from a plain question": (ok, shared_fig),
        "an unknown asset": (ok, uuid.uuid4()),
        "an unknown question": (uuid.uuid4(), fig),
        **{label: (question, fig) for label, question in hidden.items()},
    }.items():
        refused = client.get(asset_url(question, asset))
        assert refused.status_code == 404, (label, refused.status_code)
        assert "public" not in refused.headers.get("cache-control", ""), label
        assert refused.headers["content-type"].startswith("application/problem+json"), label

    # what is not an image is not served, even when the question refers to it
    async def make_it_a_pdf() -> None:
        async with tenant_transaction(SYSTEM) as session:
            await session.execute(
                text("UPDATE assets SET mime_type = 'application/pdf' WHERE id = :a"), {"a": other_fig}
            )

    run(make_it_a_pdf())
    assert client.get(asset_url(other, other_fig)).status_code == 404

    # the authenticated asset routes are exactly as closed as before
    assert client.get(f"/api/v1/assets/{fig}/signed-url").status_code == 401
    assert client.get(f"/api/v1/assets/{fig}/download").status_code != 200


# --- `--publish-owned` ------------------------------------------------------------------------------------------------

AUDIT = "Ban biên tập H2Edu quyết định: bài tự soạn từ câu hỏi H2Edu sở hữu"


async def _topic(code: str) -> uuid.UUID:
    async with tenant_transaction(SYSTEM) as session:
        return (
            await session.execute(
                text(
                    "INSERT INTO taxonomy_nodes (tenant_id, visibility_scope, node_type, code, code_path) "
                    "VALUES (:t, 'SYSTEM_PUBLIC', 'TOPIC', :c, CAST(:path AS ltree)) RETURNING id"
                ),
                {"t": SYSTEM, "c": code, "path": code},
            )
        ).scalar_one()


def _lesson_args(*extra: str):
    return lessons.build_parser().parse_args(["--offline", "--min-questions", "1", *extra])


async def _lesson(slug: str):
    async with tenant_transaction(SYSTEM) as session:
        return (
            await session.execute(
                text(
                    "SELECT i.publication_status, i.verification_status, i.rights_status, i.access_tier, "
                    "i.visibility_scope, (SELECT count(*) FROM publications p WHERE p.entity_id = i.id) AS logged "
                    "FROM content_items i WHERE i.slug = :s"
                ),
                {"s": slug},
            )
        ).mappings().first()


async def _decisions(reason: str) -> int:
    async with tenant_transaction(SYSTEM) as session:
        return (
            await session.execute(
                text(
                    "SELECT count(*) FROM review_decisions d JOIN review_tasks t ON t.id = d.review_task_id "
                    "WHERE t.entity_type = 'CONTENT_VERSION' AND d.reason = :r"
                ),
                {"r": reason},
            )
        ).scalar_one()


def test_a_lesson_is_a_draft_unless_the_operator_publishes_it_with_a_reason(client, world):  # noqa: F811
    tag = uuid.uuid4().hex[:6].upper()
    code = f"SEODRAFT_{tag}"
    topic = run(_topic(code))
    for n in range(3):
        run(_question(SYSTEM, f"OWN-{tag}-{n}", topic=topic))
    slug = lessons.slug_for(code)

    drafts = run(lessons.generate(_lesson_args()))  # no --publish-owned: as ever
    assert slug in [c["slug"] for c in drafts["created"]] and "published" not in drafts, drafts
    assert run(_lesson(slug))["publication_status"] == "DRAFT"
    assert client.get(f"/api/v1/content/by-slug/{slug}").status_code == 404
    listed = client.get("/api/v1/content/published", params={"limit": 500}).json()["items"]
    assert slug not in [i["slug"] for i in listed]


def test_publish_owned_needs_a_reason_the_system_tenant_and_the_offline_template(world):  # noqa: F811
    publisher = ["--publisher-user-id", str(world["user_a"])]
    for label, extra in {
        "no reason": ["--publish-owned", *publisher],
        "a reason too short": ["--publish-owned", "--audit-reason", "ok", *publisher],
        "a tenant": ["--publish-owned", "--audit-reason", AUDIT, "--tenant", "h2edu-demo", *publisher],
    }.items():
        report = run(lessons.generate(_lesson_args(*extra)))
        assert "error" in report and "published" not in report, (label, report)
    no_template = lessons.build_parser().parse_args(["--publish-owned", "--audit-reason", AUDIT, *publisher])
    assert "--offline" in run(lessons.generate(no_template))["error"]
    assert lessons.main(["--publish-owned"]) == 2, "refused before the database is touched"


def test_publish_owned_publishes_only_lessons_built_from_owned_verified_free_questions(client, world):  # noqa: F811
    tag = uuid.uuid4().hex[:6].upper()
    codes = {"own": f"SEOOWN_{tag}", "derived": f"SEODER_{tag}", "paid": f"SEOPAID_{tag}"}
    topics = {kind: run(_topic(code)) for kind, code in codes.items()}
    for n in range(3):
        run(_question(SYSTEM, f"OWN-{tag}-{n}", topic=topics["own"], stem=f"Tính đạo hàm số {n}"))
    run(_question(SYSTEM, f"DER-{tag}-0", topic=topics["derived"]))
    run(_question(SYSTEM, f"DER-{tag}-1", topic=topics["derived"], rights="ALLOWED_DERIVATIVE"))  # one is not ours
    run(_question(SYSTEM, f"PAID-{tag}-0", topic=topics["paid"], tier="STUDENT_PRO"))  # a paid one is never quoted
    slugs = {kind: lessons.slug_for(code) for kind, code in codes.items()}
    args = _lesson_args("--publish-owned", "--audit-reason", AUDIT, "--publisher-user-id", str(world["user_a"]))

    report = run(lessons.generate(args))
    assert "error" not in report, report
    assert [p["slug"] for p in report["published"] if tag.lower() in p["slug"]] == [slugs["own"]], report
    blocked = {b["slug"]: b["reason"] for b in report["publish_blocked"] if tag.lower() in b["slug"]}
    assert blocked == {
        slugs["derived"]: "SOURCES_NOT_OWNED_VERIFIED_FREE:1_OF_2",
        slugs["paid"]: "SOURCES_NOT_OWNED_VERIFIED_FREE:1_OF_1",
    }, blocked
    assert report["audit_reason"] == AUDIT

    published = run(_lesson(slugs["own"]))
    assert (published["publication_status"], published["verification_status"], published["rights_status"]) == (
        "PUBLISHED", "VERIFIED", "OWNED",
    )  # fmt: skip
    assert (published["access_tier"], published["visibility_scope"]) == ("FREE", "SYSTEM_PUBLIC")
    assert published["logged"] == 1, "one row in the publication log"
    assert run(_decisions(AUDIT)) >= 1, "the operator's reason is recorded as a review decision"
    for kind in ("derived", "paid"):
        assert run(_lesson(slugs[kind]))["publication_status"] == "DRAFT", kind

    # it is on the public listing and a visitor reads it, with the five blocks
    listed = client.get("/api/v1/content/published", params={"limit": 500}).json()["items"]
    assert slugs["own"] in [i["slug"] for i in listed]
    assert not {slugs["derived"], slugs["paid"]} & {i["slug"] for i in listed}
    read = client.get(f"/api/v1/content/by-slug/{slugs['own']}")
    assert read.status_code == 200, read.text
    assert [b["block_type"] for b in read.json()["version"]["blocks"]] == [
        "THEORY_SUMMARY", "FORMULA_BOX", "METHOD_STEPS", "WORKED_EXAMPLE", "TIP_WARNING",
    ]  # fmt: skip
    for body in (read.text,):
        assert "SECRET-RATIONALE" not in body and "correct_option" not in body, "no answer in a lesson"
    assert client.get(f"/api/v1/content/by-slug/{slugs['derived']}").status_code == 404

    again = run(lessons.generate(args))  # idempotent: nothing is created or published twice
    assert not [c for c in again["created"] if tag.lower() in c["slug"]], again
    assert [a for a in again["already_there"] if tag.lower() in a] and not again["published"], again


def test_a_dry_run_with_publish_owned_publishes_nothing(world):  # noqa: F811
    tag = uuid.uuid4().hex[:6].upper()
    code = f"SEODRY_{tag}"
    topic = run(_topic(code))
    run(_question(SYSTEM, f"DRY-{tag}-0", topic=topic))
    slug = lessons.slug_for(code)
    publisher = str(world["user_a"])
    args = _lesson_args("--dry-run", "--publish-owned", "--audit-reason", AUDIT, "--publisher-user-id", publisher)
    report = run(lessons.generate(args))
    assert slug in [p["slug"] for p in report["published"]], "the report says what would be published"
    assert run(_lesson(slug)) is None, "and nothing was kept"


# --- the public curriculum tree ---------------------------------------------------------------------------------------


async def _framework(
    tenant: uuid.UUID, code: str, *, status="PUBLISHED", scope="SYSTEM_PUBLIC", band="GRADE_12"
) -> uuid.UUID:
    """A curriculum version of two chapters and a lesson under the first, by SQL."""
    version_id, chapter_1, chapter_2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with tenant_transaction(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO curriculum_versions (id, tenant_id, visibility_scope, code, name, subject_code, "
                "grade_band, version_label, status) VALUES (:v, :t, :sc, :c, :n, 'MATH', :band, 'KNTT', :st)"
            ),
            {"v": version_id, "t": tenant, "sc": scope, "c": code, "n": f"Toán {code}", "band": band, "st": status},
        )
        for node_id, parent, level, node_code, title, order in (
            (chapter_2, None, "CHAPTER", "c2", "Chương 2", 2),
            (chapter_1, None, "CHAPTER", "c1", "Chương 1", 1),
            (uuid.uuid4(), chapter_1, "LESSON", "c1.b1", "Bài 1", 1),
        ):
            await session.execute(
                text(
                    "INSERT INTO curriculum_nodes (id, tenant_id, curriculum_version_id, parent_id, node_level, code, "
                    "title, sequence_order) VALUES (:i, :t, :v, :p, :lv, :c, :ti, :o)"
                ),
                {"i": node_id, "t": tenant, "v": version_id, "p": parent, "lv": level, "c": node_code,
                 "ti": title, "o": order},
            )  # fmt: skip
    return version_id


def test_the_public_curriculum_tree_is_the_published_system_frameworks_and_nothing_else(client, world):  # noqa: F811
    tag = uuid.uuid4().hex[:6]
    shown = run(_framework(SYSTEM, f"seo-{tag}-12"))
    run(_framework(SYSTEM, f"seo-{tag}-11", band="GRADE_11"))
    hidden = {
        "a draft": run(_framework(SYSTEM, f"seo-{tag}-draft", status="DRAFT")),
        "an archived one": run(_framework(SYSTEM, f"seo-{tag}-old", status="ARCHIVED")),
        "a private one of the system tenant": run(_framework(SYSTEM, f"seo-{tag}-priv", scope="TENANT_PRIVATE")),
        "a school's": run(_framework(world["a"], f"seo-{tag}-school", scope="TENANT_PRIVATE")),
    }

    response = client.get("/api/v1/curriculum/public/tree")  # no credential of any kind
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "public, max-age=3600"
    assert set(response.json()) == {"versions"}
    versions = {v["code"]: v for v in response.json()["versions"]}
    mine = {code: v for code, v in versions.items() if tag in code}
    assert sorted(mine) == [f"seo-{tag}-11", f"seo-{tag}-12"], "only published, SYSTEM_PUBLIC, system-tenant versions"
    twelve = mine[f"seo-{tag}-12"]
    assert set(twelve) == {"id", "code", "title", "subject_code", "grade_level", "nodes"}
    assert twelve["id"] == str(shown) and twelve["title"] == f"Toán seo-{tag}-12" and twelve["subject_code"] == "MATH"
    assert twelve["grade_level"] == 12 and mine[f"seo-{tag}-11"]["grade_level"] == 11, "a number: `toan-12` on the site"
    nodes = {n["code"]: n for n in twelve["nodes"]}
    assert set(nodes["c1"]) == {"id", "code", "title", "parent_id", "sort_order"}, "nothing internal"
    assert nodes["c1.b1"]["parent_id"] == nodes["c1"]["id"] and nodes["c1"]["parent_id"] is None
    assert [n["code"] for n in twelve["nodes"]][:2] == ["c1", "c1.b1"], "by sort_order, then code"
    assert nodes["c1"]["sort_order"] == 1 and nodes["c2"]["sort_order"] == 2
    for word in ("tenant_id", "node_level", "visibility_scope", "version_label"):
        assert word not in response.text, word
    assert not {str(i) for i in hidden.values()} & {v["id"] for v in versions.values()}

    # no credential is read: a bad token changes nothing for a route that has no sign-in
    again = client.get("/api/v1/curriculum/public/tree", headers={"Authorization": "Bearer not.a.token"})
    assert again.status_code == 200 and again.json() == response.json()


# --- the promotion script: the pure rules -----------------------------------------------------------------------------


def _candidate(**overrides):
    base = {
        "question_id": uuid.uuid4(), "version_id": uuid.uuid4(), "stable_code": "CRW-X-1", "item_type": "SINGLE_CHOICE",
        "stem": "Tính đạo hàm của hàm số $y = x^2$ tại điểm $x = 1$",
        "options": tuple((k, f"Đáp án {k}") for k in "ABCD"),
        "answer": {"correct_option": "B"}, "solution": "Áp dụng công thức đạo hàm của hàm lũy thừa, ta có kết quả.",
        "needs_review": False, "numeric_check": None, "rights": "ALLOWED_DERIVATIVE", "verification": "UNCHECKED",
        "topic_id": uuid.uuid4(), "subject": "TOAN",
    }  # fmt: skip
    return promote.Candidate(**{**base, **overrides})


def test_the_quality_bar_of_the_pilot_bank():
    assert promote.quality_problem(_candidate()) is None
    four = tuple((k, t) for k, t in zip("ABCD", ("1", "2", "3", "4"), strict=True))
    cases = {
        "STEM_TOO_SHORT": _candidate(stem="Tính $x$"),
        "STEM_LEFTOVERS": _candidate(stem="Tính đạo hàm <b>của</b> hàm số $y = x^2$ tại một điểm"),
        "STEM_BAD_MATH": _candidate(stem="Tính đạo hàm của hàm số $y = x^2 tại điểm $x = 1$ ngay"),
        "NEEDS_FIGURE": _candidate(stem="Cho hàm số có đồ thị như hình vẽ, tìm số điểm cực trị của hàm số"),
        "OPTIONS_INVALID": _candidate(options=(("A", "1"), ("B", "2"), ("C", "3"))),
        "KEY_INVALID": _candidate(answer={"correct_option": "E"}),
        "NO_SOLUTION": _candidate(solution="Chọn B"),
        "NEEDS_REVIEW_FLAG": _candidate(needs_review=True),
        "NUMERIC_MISMATCH": _candidate(numeric_check="MISMATCH"),
        "DISPUTED": _candidate(verification="DISPUTED"),
        "RIGHTS_NOT_CLEARED": _candidate(rights="PENDING_REVIEW"),
        "UNSUPPORTED_TYPE": _candidate(item_type="ESSAY", options=()),
    }
    for expected, candidate in cases.items():
        assert promote.quality_problem(candidate) == expected, expected
    twin_options = (("A", "1"), ("B", "1"), ("C", "3"), ("D", "4"))
    assert promote.quality_problem(_candidate(options=twin_options)) == "OPTIONS_INVALID"
    assert promote.quality_problem(_candidate(options=four)) is None
    # the operator's rights decision lets a PENDING_REVIEW question through, and only that one
    pending = _candidate(rights="PENDING_REVIEW")
    assert promote.quality_problem(pending, clear_pending_to="ALLOWED_DERIVATIVE") is None
    assert promote.quality_problem(_candidate(rights="TAKEDOWN"), clear_pending_to="ALLOWED_DERIVATIVE") == (
        "RIGHTS_NOT_CLEARED"
    )
    statements = {"a": True, "b": False, "c": True, "d": True}
    cluster = _candidate(item_type="CLUSTER_TRUE_FALSE", options=tuple((k, f"Ý {k}") for k in "abcd"),
                         answer={"statements": statements})  # fmt: skip
    assert promote.quality_problem(cluster) is None
    partial = _candidate(**{**vars_of(cluster), "answer": {"statements": {"a": True}}})
    assert promote.quality_problem(partial) == "KEY_INVALID"
    numeric = _candidate(item_type="SHORT_NUMERIC", options=(), answer={"value": "-2,5"})
    assert promote.quality_problem(numeric) is None
    assert promote.quality_problem(_candidate(**{**vars_of(numeric), "answer": {"value": "abc"}})) == "KEY_INVALID"


def vars_of(c) -> dict:
    return {name: getattr(c, name) for name in c.__dataclass_fields__}


def test_the_subjects_of_the_taxonomy_roots():
    family = promote.subject_family
    assert [family(r) for r in ("TOAN_12", "TOAN_10", "VAT_LI_11", "HOA_HOC_10", "SINH_HOC_12", "TIENG_ANH_12")] == [
        "TOAN", "TOAN", "VAT_LI", "HOA_HOC", "SINH_HOC", "TIENG_ANH",
    ]  # fmt: skip
    assert [family(r) for r in ("ON_THI_THPT_TOAN", "ON_THI_THPT_TOAN_TO_HOP", "ON_THI_THPT_VAT_LI")] == [
        "TOAN", "TOAN", "VAT_LI",
    ]  # fmt: skip
    for out in ("TOAN_1", "TOAN_6", "TOAN_7", "ON_THI_VAO_10_TOAN", "LICH_SU_12", "DIA_LI_10", "CONG_NGHE_6", "", None):
        assert family(out) is None, out
    assert family("TOAN_12", ("VAT_LI",)) is None, "a subject that was not asked for"
    assert promote.subject_label("MATH") == "Toán" and promote.subject_label("PHYSICS") == "Vật lí"
    assert promote.subject_label("TOAN_12") == "Toán" and promote.subject_label(None) == "other / no topic"


def test_the_pilot_bank_is_shared_equally_between_subjects_and_spread_over_topics():
    q = promote.quotas
    assert q(9, {"A": 10, "B": 2, "C": 10}) == {"A": 4, "B": 2, "C": 3}, "B has only 2: its share goes to the others"
    assert q(3000, {s: 10_000 for s in "ABCDE"}) == {s: 600 for s in "ABCDE"}
    assert q(7, {"A": 100, "B": 100, "C": 100}) == {"A": 3, "B": 2, "C": 2}, "the remainder one by one"
    assert q(100, {"A": 3, "B": 4}) == {"A": 3, "B": 4}, "never more than there is"
    assert q(5, {"A": 0, "B": 9}) == {"A": 0, "B": 5} and q(2, {"A": 9, "B": 9, "C": 9}) == {"A": 1, "B": 1, "C": 0}

    topics = {s: [uuid.uuid4() for _ in range(3)] for s in ("TOAN", "VAT_LI")}
    pool = [
        _candidate(subject=s, topic_id=topics[s][n % 3], stable_code=f"CRW-{s}-{n}")
        for s in topics for n in range(30)
    ]  # fmt: skip
    pool.append(_candidate(subject="TOAN", topic_id=topics["TOAN"][0], stable_code="CRW-TOAN-extra"))
    chosen = promote.select_stratified(pool, 12, ("TOAN", "VAT_LI"))
    assert [sum(1 for c in chosen if c.subject == s) for s in ("TOAN", "VAT_LI")] == [6, 6]
    for subject in ("TOAN", "VAT_LI"):
        mine = [c for c in chosen if c.subject == subject]
        assert {c.topic_id for c in mine} == set(topics[subject]), "every topic of the subject is in it"
        per_topic = {sum(1 for c in mine if c.topic_id == t) for t in topics[subject]}
        assert per_topic == {2}, "two of each: spread, not piled"
    again = promote.select_stratified(pool, 12, ("TOAN", "VAT_LI"))
    assert [c.stable_code for c in again] == [c.stable_code for c in chosen], "the same run, the same choice"
    assert len(promote.select_stratified(pool, 1000, ("TOAN", "VAT_LI"))) == len(pool)

    twin_a = _candidate(stem="Cùng một đề bài giống hệt nhau $x$")
    twin_b = _candidate(stem="cùng một  đề bài giống hệt nhau $x$")
    kept, dropped = promote.dedupe([twin_a, twin_b, _candidate(stem="Một đề bài khác hẳn có $x + 1 = 2$")])
    assert (len(kept), dropped) == (2, 1)


def _args(*argv: str):
    return promote.normalize(promote.build_parser().parse_args(list(argv)))


def test_the_script_is_a_dry_run_unless_applied_and_apply_needs_its_papers():
    reason, operator = "Ban biên tập H2Edu quyết định: dùng kho này cho nhóm giáo viên pilot", str(uuid.uuid4())
    assert promote.check_args(_args("--promote-pilot-bank")) is None and not _args("--promote-pilot-bank").apply
    assert "choose a mode" in promote.check_args(_args())
    assert "exclude each other" in promote.check_args(_args("--promote-pilot-bank", "--apply", "--dry-run"))
    full = [
        "--promote-pilot-bank", "--apply", "--audit-reason", reason, "--operator-user-id", operator, "--json-out", "x",
    ]  # fmt: skip
    assert promote.check_args(_args(*full)) is None
    pairs = {"--audit-reason": (2, 4), "--operator-user-id": (4, 6), "--json-out": (6, 8)}  # (first, after) in `full`
    for flag, (first, after) in pairs.items():
        refused = promote.check_args(_args(*full[:first], *full[after:]))
        assert refused and refused.startswith("--apply needs") and flag in refused, flag
    too_short = promote.check_args(_args(*full[:3], "ok", *full[4:]))
    assert too_short and "--audit-reason" in too_short, "a reason of two letters is no reason"
    # what is not H2Edu's own never goes to SYSTEM_PUBLIC, whatever the operator says
    for prefix in ("PDF-", "pdf-", "SIM-", "CRW-", "LEG-"):
        assert "refused" in promote.check_args(_args("--seed-system-public", "--seed-prefix", prefix)), prefix
    assert promote.check_args(_args("--seed-system-public", "--seed-prefix", "DEMO-", "--seed-prefix", "H2E-")) is None
    assert _args("--seed-system-public").seed_prefix == ["DEMO-"], "a default, not a list a given value is added to"
    assert "unknown subject" in promote.check_args(_args("--promote-pilot-bank", "--subjects", "LICH_SU"))
    assert promote.main(["--promote-pilot-bank", "--apply"]) == 2, "refused before the database is touched"


# --- the promotion script, on real rows -------------------------------------------------------------------------------

REASON = "Ban biên tập H2Edu quyết định: dùng kho này cho nhóm giáo viên pilot"
CLEAR = ("--clear-pending-rights", "ALLOWED_DERIVATIVE")


async def _slug(tenant: uuid.UUID) -> str:
    async with tenant_transaction(SYSTEM) as session:
        return (await session.execute(text("SELECT slug FROM tenants WHERE id = :t"), {"t": tenant})).scalar_one()


async def _node(path: str) -> uuid.UUID:
    """A taxonomy node of the system tenant at `path` ("TOAN_12.A1B2"): the root is the subject, the rest a topic."""
    async with tenant_transaction(SYSTEM) as session:
        return (
            await session.execute(
                text(
                    "INSERT INTO taxonomy_nodes (tenant_id, visibility_scope, node_type, code, code_path) "
                    "VALUES (:t, 'SYSTEM_PUBLIC', 'TOPIC', :c, CAST(:p AS ltree)) RETURNING id"
                ),
                {"t": SYSTEM, "c": path.split(".")[-1], "p": path},
            )
        ).scalar_one()


async def _states(tenant: uuid.UUID, tag: str) -> dict[str, tuple]:
    async with tenant_transaction(tenant) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT stable_code, publication_status, visibility_scope, rights_status, verification_status, "
                    "access_tier FROM questions WHERE tenant_id = :t AND stable_code LIKE :p"
                ),
                {"t": tenant, "p": f"%{tag}%"},
            )
        ).all()
    return {r[0]: tuple(r[1:]) for r in rows}


async def _decisions_with(reason: str) -> int:
    async with tenant_transaction(SYSTEM) as session:
        return (
            await session.execute(
                text(
                    "SELECT count(*) FROM review_decisions d JOIN review_tasks t ON t.id = d.review_task_id "
                    "WHERE t.entity_type = 'QUESTION_VERSION' AND d.reason = :r"
                ),
                {"r": reason},
            )
        ).scalar_one()


def _pilot_args(world, *extra: str, apply=False):  # noqa: F811
    argv = ["--promote-pilot-bank", "--pilot-tenant", run(_slug(world["a"])), *extra]
    if apply:
        argv += ["--apply", "--audit-reason", REASON, "--operator-user-id", str(world["user_a"]), "--json-out", "x"]
    return _args(*argv)


@pytest.fixture
def pilot(world):  # noqa: F811
    """A pilot tenant (the school `a`) with crawled DRAFT questions, good and bad, under two subjects."""
    tag = uuid.uuid4().hex[:6].upper()
    nodes = {
        "toan_1": run(_node(f"TOAN_12.T{tag}1")), "toan_2": run(_node(f"TOAN_12.T{tag}2")),
        "ly_1": run(_node(f"VAT_LI_11.L{tag}1")), "ly_2": run(_node(f"VAT_LI_11.L{tag}2")),
        "entrance": run(_node(f"ON_THI_VAO_10_TOAN.E{tag}")), "history": run(_node(f"LICH_SU_12.H{tag}")),
    }  # fmt: skip
    good = {"stem": "Tính đạo hàm của hàm số bậc hai tại một điểm", "solution": "Áp dụng công thức đạo hàm lũy thừa."}

    def draft(code, topic, **extra):
        crawled = {"scope": "TENANT_PRIVATE", "publish": False, "rights": "PENDING_REVIEW", "verification": "UNCHECKED"}
        return run(_question(world["a"], f"CRW-{tag}-{code}", topic=nodes[topic], **{**crawled, **good, **extra}))

    made = {"tag": tag, "good": [], "nodes": nodes}
    for n, topic in enumerate(("toan_1", "toan_1", "toan_2", "toan_2", "ly_1", "ly_1", "ly_2", "ly_2")):
        draft(f"GOOD{n}", topic)
        made["good"].append(f"CRW-{tag}-GOOD{n}")
    draft("NOSOL", "toan_1", solution="Chọn B")
    draft("FIGURE", "toan_1", stem="Cho hàm số có đồ thị như hình vẽ, tìm số điểm cực trị của hàm số")
    draft("THREE", "ly_1", options=[{"key": k, "text": f"Ý {k}"} for k in "ABC"])
    draft("ESSAY", "toan_2", item_type="ESSAY", options=[], answer={"rubric": "Thang điểm", "max_points": 1})
    draft("ENTRANCE", "entrance")  # grade-10 entrance exam: not a subject of the pilot bank
    draft("HISTORY", "history")  # a subject the pilot bank does not cover
    # a teacher's unconfirmed upload draft: not the crawler's, so never in the pool
    run(_question(world["a"], f"PDF-{tag}-DRAFT", scope="TENANT_PRIVATE", publish=False, rights="OWNED",
                  verification="UNCHECKED", topic=nodes["toan_1"], **good))  # fmt: skip
    return made


def test_a_dry_run_reads_the_pilot_bank_and_writes_nothing(world, pilot):  # noqa: F811
    before = run(_states(world["a"], pilot["tag"]))
    report = run(promote.run(_pilot_args(world, *CLEAR, "--limit", "6")))
    assert report["mode"] == "DRY RUN" and "error" not in report, report
    p = report["promote_pilot_bank"]
    assert (p["eligible"], p["selected"]) == (8, 6) and p["selected_by_subject"]["Toán"] == 3
    assert p["rejected"] == {"NO_SOLUTION": 1, "NEEDS_FIGURE": 1, "OPTIONS_INVALID": 1, "UNSUPPORTED_TYPE": 1}
    assert "promoted" not in p and "after" not in report
    assert run(_states(world["a"], pilot["tag"])) == before, "nothing was written"


def test_the_pilot_bank_is_promoted_privately_by_the_book_and_never_reaches_a_visitor(client, world, pilot):  # noqa: F811
    tag, a = pilot["tag"], world["a"]
    report = run(promote.run(_pilot_args(world, *CLEAR, "--limit", "6", apply=True)))
    assert "error" not in report, report
    p = report["promote_pilot_bank"]
    assert (p["promoted"], p["failed"]) == (6, {}), p
    assert {m["subject"] for m in p["promoted_questions"]} == {"TOAN", "VAT_LI"}
    assert {m["previous_rights"] for m in p["promoted_questions"]} == {"PENDING_REVIEW"}, "what it was is on record"
    assert report["after"]["pilot_questions_published"] == report["before"]["pilot_questions_published"] + 6

    states = run(_states(a, tag))
    published = {code: s for code, s in states.items() if s[0] == "PUBLISHED"}
    assert len(published) == 6 and all(c in pilot["good"] for c in published), published
    assert set(published.values()) == {("PUBLISHED", "TENANT_PRIVATE", "ALLOWED_DERIVATIVE", "VERIFIED", "FREE")}
    assert [sum(1 for c in published if f"-GOOD{n}" in c) for n in range(8)].count(1) == 6
    still_draft = {code: s for code, s in states.items() if s[0] == "DRAFT"}
    left = {c.split("-", 2)[2] for c in still_draft}
    assert left >= {"NOSOL", "FIGURE", "THREE", "ESSAY", "ENTRANCE", "HISTORY", "DRAFT"}, left
    assert states[f"PDF-{tag}-DRAFT"][0] == "DRAFT" and states[f"PDF-{tag}-DRAFT"][2] == "OWNED", "not touched"
    assert run(_decisions_with(REASON)) == 6, "every promotion carries the operator's reason as a review decision"

    # private to the school: a visitor, and the system tenant's public list, see none of it
    assert not _walk(client, 500, tag), "not on /questions/published"
    ids = [m["question_id"] for m in p["promoted_questions"]]
    assert all(client.get(f"/api/v1/questions/published/{qid}").status_code == 404 for qid in ids)
    assert run(_states(SYSTEM, tag)) == {}, "nothing was created in the system tenant"

    # the next runs take the rest (never twice the same), then there is nothing left
    second = run(promote.run(_pilot_args(world, *CLEAR, "--limit", "6", apply=True)))["promote_pilot_bank"]
    assert second["promoted"] == 2 and second["eligible"] == 2, second
    third = run(promote.run(_pilot_args(world, *CLEAR, "--limit", "6", apply=True)))["promote_pilot_bank"]
    assert third["promoted"] == 0 and third["eligible"] == 0, third


def test_without_the_rights_decision_a_pending_review_question_is_not_promoted(world, pilot):  # noqa: F811
    tag = pilot["tag"]
    good = {"stem": "Tính đạo hàm của hàm số bậc hai tại một điểm", "solution": "Áp dụng công thức đạo hàm lũy thừa."}
    run(_question(world["a"], f"CRW-{tag}-CLEARED", scope="TENANT_PRIVATE", publish=False, rights="ALLOWED_DERIVATIVE",
                  verification="UNCHECKED", topic=pilot["nodes"]["toan_1"], **good))  # fmt: skip
    report = run(promote.run(_pilot_args(world, "--limit", "50", apply=True)))
    p = report["promote_pilot_bank"]
    assert p["rejected"]["RIGHTS_NOT_CLEARED"] == 8, "the eight good drafts: their rights are PENDING_REVIEW"
    assert (p["eligible"], p["promoted"]) == (1, 1), "only the one whose rights were already cleared"
    states = run(_states(world["a"], tag))
    assert states[f"CRW-{tag}-CLEARED"][0] == "PUBLISHED" and states[f"CRW-{tag}-CLEARED"][2] == "ALLOWED_DERIVATIVE"
    assert all(s[0] == "DRAFT" and s[2] == "PENDING_REVIEW" for c, s in states.items() if "-GOOD" in c), "untouched"


def test_the_pilot_bank_cannot_be_the_system_tenant_and_apply_checks_its_user(world, pilot):  # noqa: F811
    system = promote.run(_args("--promote-pilot-bank", "--pilot-tenant", "system-public"))
    assert "cannot be the system tenant" in run(system)["error"]
    slug = run(_slug(world["a"]))
    nobody = _args("--promote-pilot-bank", "--pilot-tenant", slug, "--apply", "--audit-reason", REASON,
                   "--operator-user-id", str(uuid.uuid4()), "--json-out", "x")  # fmt: skip
    assert "is not a user" in run(promote.run(nobody))["error"]
    assert run(_states(world["a"], pilot["tag"]))[f"CRW-{pilot['tag']}-GOOD0"][0] == "DRAFT"


def test_system_public_gets_only_what_h2edu_wrote_and_its_lessons(client, world):  # noqa: F811
    tag = uuid.uuid4().hex[:6].upper()
    topic_path = f"SEODEMO{tag}"
    topic = run(_node(f"{topic_path}.TOPIC{tag}"))

    def own(code, **extra):
        defaults = {"scope": "TENANT_PRIVATE", "rights": "OWNED", "verification": "VERIFIED", "topic": topic}
        return run(_question(world["a"], code, **{**defaults, **extra}))

    sources = [own(f"DEMO-{tag}-{n}", stem=f"Tính đạo hàm số {n} của hàm số") for n in range(3)]
    own(f"PDF-{tag}-OWNED")  # OWNED because the uploader says so: someone else's paper, never copied
    own(f"SIM-{tag}-OWNED")
    own(f"DEMO-{tag}-PRO", tier="STUDENT_PRO")  # paid: not a source
    own(f"DEMO-{tag}-DRAFT", publish=False)  # not published: not a source
    own(f"DEMO-{tag}-DERIVATIVE", rights="ALLOWED_DERIVATIVE")  # published, but not H2Edu's own: not a source
    own(f"DEMO-{tag}-PICTURE", media=[uuid.uuid4()])  # a file of the source tenant: left out
    argv = ["--seed-system-public", "--pilot-tenant", run(_slug(world["a"])), "--min-topic-questions", "3"]

    dry = run(promote.run(_args(*argv)))["seed_system_public"]
    assert (dry["sources"], dry["to_create"]) == (4, 3) and dry["skipped"] == {"HAS_PICTURE_OR_STIMULUS": 1}, dry
    assert run(_states(SYSTEM, tag)) == {}, "a dry run creates nothing"

    operator = str(world["user_a"])
    applied = [*argv, "--apply", "--audit-reason", REASON, "--operator-user-id", operator, "--json-out", "x"]
    report = run(promote.run(_args(*applied)))
    assert "error" not in report, report
    seeded = report["seed_system_public"]
    assert (seeded["created"], seeded["failed"]) == (3, {}), seeded
    counted = "system_public_questions_published"
    assert report["after"][counted] == report["before"][counted] + 3

    states = run(_states(SYSTEM, tag))
    assert sorted(states) == [f"SYS-DEMO-{tag}-{n}" for n in range(3)], "only the H2Edu-written, published, free ones"
    assert set(states.values()) == {("PUBLISHED", "SYSTEM_PUBLIC", "OWNED", "VERIFIED", "FREE")}

    # a visitor reads them: in the list, in the detail; the detail has the public answer of a FREE question (key and
    # solution steps, in their own fields) and nothing else of the answer record
    listed = {i["stable_code"]: i["id"] for i in _walk(client, 500, tag)}
    assert sorted(listed) == sorted(states)
    detail = client.get(f"/api/v1/questions/published/{listed[f'SYS-DEMO-{tag}-0']}")
    assert detail.status_code == 200 and "Tính đạo hàm số 0" in detail.json()["shown_version"]["stem"]["text"]
    assert detail.json()["correct_answer"] is not None
    for word in ("answer_schema", "rationale", "SECRET-RUBRIC", "provenance"):
        assert word not in detail.text, word
    assert sources and run(_states(world["a"], tag))[f"DEMO-{tag}-0"][0] == "PUBLISHED", "the source stays as it was"

    # and the lesson of their topic is published, from sources that are all OWNED, VERIFIED and FREE
    lesson = report["seed_system_public"]["lessons"]
    slug = lessons.slug_for(f"TOPIC{tag}")
    assert [p["slug"] for p in lesson["published"] if p["slug"] == slug] == [slug], lesson
    read = client.get(f"/api/v1/content/by-slug/{slug}")
    assert read.status_code == 200 and "SECRET-RATIONALE" not in read.text
    assert slug in [i["slug"] for i in client.get("/api/v1/content/published", params={"limit": 500}).json()["items"]]

    again = run(promote.run(_args(*applied)))["seed_system_public"]  # idempotent
    assert (again["to_create"], again["skipped"]) == (0, {"ALREADY_THERE": 3, "HAS_PICTURE_OR_STIMULUS": 1}), again
    assert again["created"] == 0 and run(_states(SYSTEM, tag)) == states
