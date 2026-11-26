"""GĐ 2A against PostgreSQL: a listening question on an AUDIO_CLIP (its transcript out of the exam room's reach), the
language frameworks / packs / vocabulary seed, the vocabulary API (public decks, subscribe by copy, today's FSRS queue,
CRUD of one's own cards) and the AI tutor's model hook under the GATE-08 exam lock."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.config import get_settings
from app.db import SessionLocal
from app.modules.assets.router import router as assets_router
from app.modules.flashcards.public import PUBLIC_VOCAB_DECKS, seed_public_vocab_decks
from app.modules.flashcards.router import router as flashcards_router
from app.modules.frameworks.public import seed_language_frameworks_and_scoring
from app.modules.questions.public import (
    QuestionValidationFailedError,
    StimulusInput,
    create_question,
)
from app.modules.tutor import router as tutor_router_module
from app.modules.tutor.router import router as tutor_router
from app.modules.vertical_packs.public import seed_language_vertical_packs
from app.platform.auth_context import mint_hs256_token
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID, Tenant
from app.platform.tenancy import DbRole, tenant_transaction
from tests.test_assets_db import _make_pdf_bytes
from tests.test_audio_assets import _upload as upload_asset
from tests.test_audio_assets import mp3_id3

SYSTEM = SYSTEM_PUBLIC_TENANT_ID


def run(coro):
    return asyncio.run(coro)


def _client() -> TestClient:
    app = FastAPI()
    for r in (assets_router, flashcards_router, tutor_router):
        app.include_router(r)
    return TestClient(app)


def _headers(tenant: uuid.UUID, membership: uuid.UUID, user: uuid.UUID, tier: str = "FREE", roles=("LEARNER",)):
    token = mint_hs256_token(
        secret=get_settings().secret_key, user_id=user, tenant_id=tenant, membership_id=membership,
        roles=list(roles), entitlement_tier=tier, issued_at=int(time.time()), ttl_seconds=900,
    )  # fmt: skip
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world() -> dict[str, Any]:
    async def create():
        tag = uuid.uuid4().hex[:8]
        async with SessionLocal() as session, session.begin():
            school = Tenant(slug=f"lang-{tag}", name="Language school")
            session.add(school)
            await session.flush()
            people = {}
            for who in ("anna", "binh", "teacher"):
                user = (
                    await session.execute(
                        text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                        {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                    )
                ).scalar_one()
                member = (
                    await session.execute(
                        text("INSERT INTO memberships (tenant_id, user_id, status, roles, entitlement_tier) "
                             "VALUES (:t, :u, 'ACTIVE', ARRAY['LEARNER'], 'FREE') RETURNING id"),
                        {"t": school.id, "u": user},
                    )
                ).scalar_one()  # fmt: skip
                people[who] = (user, member)
            return {"school": school.id, "tag": tag, **people}

    return run(create())


def _h(world, who: str, **kw):
    user, member = world[who]
    return _headers(world["school"], member, user, **kw)


# --- the listening clip ----------------------------------------------------------------------------------------------


def test_a_listening_question_on_an_audio_clip_and_its_transcript_out_of_the_exam_rooms_reach(world):
    client = _client()
    teacher = _h(world, "teacher", tier="TEACHER_PRO", roles=("TEACHER",))
    audio_id, finalized = upload_asset(client, teacher, mp3_id3(), "audio/mpeg", "part1.mp3")
    assert finalized.status_code == 200, finalized.text
    pdf_id, pdf_done = upload_asset(client, teacher, _make_pdf_bytes(1), "application/pdf", "p.pdf")
    assert pdf_done.status_code == 200
    user, _ = world["teacher"]
    line = {"start": 0, "end": 4.2, "speaker": "Receptionist", "text": "The museum opens at 9 am."}
    transcript = {"segments": [line]}

    def stimulus(asset_id: str, **kw) -> StimulusInput:
        return StimulusInput("AUDIO_CLIP", {"media": [{"type": "audio", "asset_id": asset_id}]}, **kw)

    async def create(code: str, stim: StimulusInput):
        async with tenant_transaction(world["school"], role=DbRole.APP_RW) as session:
            return await create_question(
                session, tenant_id=world["school"], created_by=user, stable_code=f"{code}-{world['tag']}",
                item_type="FILL_IN_BLANK", stem_text="The museum opens at [[1]].",
                answer_schema={"blanks": {"1": ["9 am", "nine am"]}, "max_words": 2}, stimulus=stim,
            )  # fmt: skip

    _q, version = run(create("L1", stimulus(audio_id, transcript=transcript, max_plays=1)))
    for bad_id, code in ((pdf_id, "NOT_AN_AUDIO"), (str(uuid.uuid4()), "AUDIO_NOT_FOUND")):
        with pytest.raises(QuestionValidationFailedError) as exc:
            run(create(f"L-{code}", stimulus(bad_id)))
        assert exc.value.code == code

    async def read_as(role: DbRole, columns: str):
        async with tenant_transaction(world["school"], role=role) as session:
            return (
                await session.execute(
                    text(f"SELECT {columns} FROM question_stimuli WHERE id = :s"), {"s": version.stimulus_id}
                )
            ).one()

    stored = run(read_as(DbRole.APP_RW, "stimulus_type, max_plays, transcript_json"))
    assert (stored[0], stored[1], stored[2]) == ("AUDIO_CLIP", 1, transcript)
    # the exam room's role reads the clip and its play limit, never the transcript (H-03: like the answer tables)
    assert run(read_as(DbRole.EXAM_SESSION_RW, "body_json, max_plays"))[1] == 1
    with pytest.raises((ProgrammingError, DBAPIError), match="permission denied"):
        run(read_as(DbRole.EXAM_SESSION_RW, "transcript_json"))


# --- seed ------------------------------------------------------------------------------------------------------------


def _seed() -> None:
    async def go():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            await seed_language_frameworks_and_scoring(session)
            await seed_language_vertical_packs(session)
            await seed_public_vocab_decks(session)

    run(go())


def test_the_language_seed_is_idempotent():
    _seed()
    _seed()

    async def counts():
        async with SessionLocal() as session:
            return (
                await session.execute(
                    text(
                        "SELECT (SELECT count(*) FROM assessment_frameworks WHERE code IN "
                        "('EN_THPT', 'IELTS_ACADEMIC', 'TOEIC_LR')), "
                        "(SELECT count(*) FROM framework_versions v JOIN assessment_frameworks f ON f.id = "
                        "v.framework_id WHERE f.code = 'IELTS_ACADEMIC'), "
                        "(SELECT count(*) FROM vertical_packs WHERE code IN ('EN_THPT', 'IELTS_ACADEMIC', 'TOEIC_LR') "
                        "AND is_enabled), "
                        "(SELECT count(*) FROM flashcard_decks WHERE tenant_id = :s AND visibility_scope = "
                        "'SYSTEM_PUBLIC' AND membership_id IS NULL AND title = ANY(:titles)), "
                        "(SELECT count(*) FROM scoring_scheme_versions WHERE code = 'IELTS_ACADEMIC_BANDS')"
                    ),
                    {"s": SYSTEM, "titles": [d.title for d in PUBLIC_VOCAB_DECKS]},
                )
            ).one()

    assert tuple(run(counts())) == (3, 3, 3, len(PUBLIC_VOCAB_DECKS), 1)
    assert {d.pack_code for d in PUBLIC_VOCAB_DECKS} == {"EN_THPT", "IELTS_ACADEMIC", "TOEIC_LR"}


# --- vocabulary --------------------------------------------------------------------------------------------------


def _public_deck_id(client: TestClient, pack: str) -> str:
    listed = client.get("/api/v1/flashcards/public-decks", params={"pack_code": pack})
    assert listed.status_code == 200, listed.text
    (deck,) = [d for d in listed.json()["items"] if d["title"] in {x.title for x in PUBLIC_VOCAB_DECKS}]
    return deck["id"]


def test_a_learner_subscribes_to_a_public_deck_and_reviews_todays_cards(world):
    _seed()
    client = _client()
    anna, binh = _h(world, "anna"), _h(world, "binh")

    listed = client.get("/api/v1/flashcards/public-decks")
    assert listed.headers["cache-control"] == "public, max-age=300"
    deck_id = _public_deck_id(client, "IELTS_ACADEMIC")
    detail = client.get(f"/api/v1/flashcards/public-decks/{deck_id}").json()
    assert detail["preview_only"] is False and len(detail["cards"]) == 12
    first = detail["cards"][0]
    assert first["headword"] == "analyse" and first["cefr_level"] == "B2"
    assert set(first["lexical"]) == {"phonetic_ipa", "meaning_vi", "example_sentence", "example_translation"}

    sub = client.post(f"/api/v1/flashcards/public-decks/{deck_id}/subscribe", headers=anna)
    assert sub.status_code == 201, sub.text
    copy = sub.json()["deck"]
    assert copy["source_deck_id"] == deck_id and copy["visibility_scope"] == "TENANT_PRIVATE"
    assert copy["card_count"] == 12 and copy["due_count"] == 12
    again = client.post(f"/api/v1/flashcards/public-decks/{deck_id}/subscribe", headers=anna)
    assert again.status_code == 200 and again.json()["deck"]["id"] == copy["id"], "one copy per learner"

    queue = client.get("/api/v1/flashcards/due-today", headers=anna).json()
    assert (queue["due_count"], queue["new_count"], len(queue["items"])) == (12, 12, 12)
    card = queue["items"][0]["card"]
    reviewed = client.post(f"/api/v1/flashcards/{card['id']}/review", headers=anna, json={"rating": 3})
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["interval_days"] >= 1
    after = client.get("/api/v1/flashcards/due-today", headers=anna).json()
    assert after["due_count"] == 11 and card["id"] not in {i["card"]["id"] for i in after["items"]}

    # the learner's own copy: add, edit, delete a card; another learner sees none of it
    added = client.post(
        f"/api/v1/flashcards/my-decks/{copy['id']}/cards", headers=anna,
        json={"front_md": "**hypothesis**", "back_md": "giả thuyết", "headword": "hypothesis", "cefr_level": "C1",
              "lexical": {"meaning_vi": "giả thuyết"}},
    )  # fmt: skip
    assert added.status_code == 201, added.text
    new_id = added.json()["id"]
    edited = client.put(
        f"/api/v1/flashcards/cards/{new_id}", headers=anna,
        json={"front_md": "**hypothesis** (n)", "back_md": "giả thuyết", "cefr_level": "B2"},
    )  # fmt: skip
    assert edited.status_code == 200 and edited.json()["cefr_level"] == "B2"
    bad = client.post(
        f"/api/v1/flashcards/my-decks/{copy['id']}/cards", headers=anna,
        json={"front_md": "x", "back_md": "y", "lexical": {"secret": "z"}},
    )  # fmt: skip
    assert bad.status_code == 422
    assert client.put(f"/api/v1/flashcards/cards/{new_id}", headers=binh, json={"front_md": "x", "back_md": "y"}
                      ).status_code == 404  # fmt: skip
    assert client.get(f"/api/v1/flashcards/my-decks/{copy['id']}", headers=binh).status_code == 404
    assert client.post(f"/api/v1/flashcards/my-decks/{deck_id}/cards", headers=anna,
                       json={"front_md": "x", "back_md": "y"}).status_code == 404, "a public deck is not one's own"
    assert client.delete(f"/api/v1/flashcards/cards/{new_id}", headers=anna).status_code == 204
    mine = client.get(f"/api/v1/flashcards/my-decks/{copy['id']}", headers=anna).json()
    assert len(mine["cards"]) == 12
    assert [d["id"] for d in client.get("/api/v1/flashcards/my-decks", headers=binh).json()["items"]] == []
    assert client.delete(f"/api/v1/flashcards/my-decks/{copy['id']}", headers=anna).status_code == 204
    assert client.get("/api/v1/flashcards/due-today", headers=anna).json()["due_count"] == 0


def test_a_paid_public_deck_is_a_preview_until_the_learner_has_the_tier(world):
    async def paid_deck():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            deck_id = (
                await session.execute(
                    text("INSERT INTO flashcard_decks (tenant_id, title, visibility_scope, access_tier, pack_code) "
                         "VALUES (:s, :t, 'SYSTEM_PUBLIC', 'STUDENT_PRO', 'IELTS_ACADEMIC') RETURNING id"),
                    {"s": SYSTEM, "t": f"IELTS Pro {world['tag']}"},
                )
            ).scalar_one()  # fmt: skip
            for n in range(8):
                await session.execute(
                    text("INSERT INTO flashcards (tenant_id, deck_id, front_md, back_md) VALUES (:s, :d, :f, 'b')"),
                    {"s": SYSTEM, "d": deck_id, "f": f"word {n}"},
                )
            return deck_id

    deck_id = run(paid_deck())
    client = _client()
    preview = client.get(f"/api/v1/flashcards/public-decks/{deck_id}").json()
    assert preview["preview_only"] is True and len(preview["cards"]) == 5
    subscribe = f"/api/v1/flashcards/public-decks/{deck_id}/subscribe"
    assert client.post(subscribe, headers=_h(world, "anna")).status_code == 403
    pro = client.post(subscribe, headers=_h(world, "binh", tier="STUDENT_PRO"))
    assert pro.status_code == 201 and pro.json()["deck"]["card_count"] == 8
    unknown = f"/api/v1/flashcards/public-decks/{uuid.uuid4()}/subscribe"
    assert client.post(unknown, headers=_h(world, "anna")).status_code == 404


# --- AI tutor -------------------------------------------------------------------------------------------------------


class StubSolver:
    has_provider = True

    def __init__(self, reply: str, before=None) -> None:
        self.reply, self.before, self.prompts = reply, before, []

    async def ask_json(self, prompt: str, images=()):
        self.prompts.append(prompt)
        if self.before is not None:
            await self.before()
        return {"reply": self.reply}, "stub"


async def _attempt(world, status: str) -> uuid.UUID:
    school, (_, member) = world["school"], world["anna"]
    async with SessionLocal() as session, session.begin():
        scheme = (await session.execute(text("SELECT id FROM scoring_scheme_versions LIMIT 1"))).scalar_one()
        assessment, version = uuid.uuid4(), uuid.uuid4()
        await session.execute(
            text("INSERT INTO assessments (id, tenant_id, title, subject_code, grade_band, exam_type_code) "
                 "VALUES (:a, :t, 'IELTS mock', 'ENGLISH', 'IELTS', 'IELTS_ACADEMIC')"),
            {"a": assessment, "t": school},
        )  # fmt: skip
        await session.execute(
            text("INSERT INTO assessment_versions (id, tenant_id, assessment_id, version_no, scoring_scheme_id, "
                 "duration_seconds, structure_snapshot_json) VALUES (:v, :t, :a, 1, :s, 3600, '{}'::jsonb)"),
            {"v": version, "t": school, "a": assessment, "s": scheme},
        )  # fmt: skip
        return (
            await session.execute(
                text("INSERT INTO attempts (tenant_id, assessment_version_id, membership_id, status, attempt_seed, "
                     "question_order_ids, deadline_at) VALUES (:t, :v, :m, :s, 1, ARRAY[]::uuid[], "
                     "NOW() + INTERVAL '60 minutes') RETURNING id"),
                {"t": school, "v": version, "m": member, "s": status},
            )
        ).scalar_one()  # fmt: skip


def _tutor_session(client, headers) -> str:
    opened = client.post("/api/v1/tutor/sessions", headers=headers, json={"tutor_mode": "HINT_MODE"})
    assert opened.status_code == 201, opened.text
    return opened.json()["id"]


def test_the_tutor_answers_with_the_model_when_one_is_configured_and_falls_back_to_the_template(world, monkeypatch):
    client = _client()
    anna = _h(world, "anna")
    sid = _tutor_session(client, anna)

    stub = StubSolver("Hãy xác định dạng câu điều kiện trước rồi chia động từ ở mệnh đề if [1].")
    monkeypatch.setattr(tutor_router_module, "get_tutor_solver", lambda: stub)
    turn = client.post(f"/api/v1/tutor/sessions/{sid}/messages", headers=anna,
                       json={"message_md": "Câu điều kiện loại 2 dùng thì gì?"})  # fmt: skip
    assert turn.status_code == 201, turn.text
    body = turn.json()
    assert body["reply_source"] == "LLM"
    assert body["assistant_message"]["message_md"].startswith("Hãy xác định dạng câu điều kiện")
    prompt = stub.prompts[0]
    assert "CHẾ ĐỘ GỢI Ý" in prompt and "Câu điều kiện loại 2" in prompt and "Nguồn:" in prompt

    monkeypatch.setattr(tutor_router_module, "get_tutor_solver", lambda: None)
    fallback = client.post(f"/api/v1/tutor/sessions/{sid}/messages", headers=anna, json={"message_md": "Gợi ý giúp em"})
    assert fallback.status_code == 201 and fallback.json()["reply_source"] == "TEMPLATE"


def test_an_exam_started_while_the_model_answers_locks_the_reply_and_an_open_exam_locks_the_tutor(world, monkeypatch):
    client = _client()
    anna = _h(world, "anna")
    sid = _tutor_session(client, anna)

    async def exam_starts():
        await _attempt(world, "IN_PROGRESS")

    stub = StubSolver("Gợi ý: dùng thì quá khứ đơn.", before=exam_starts)
    monkeypatch.setattr(tutor_router_module, "get_tutor_solver", lambda: stub)
    locked = client.post(f"/api/v1/tutor/sessions/{sid}/messages", headers=anna, json={"message_md": "Gợi ý giúp em"})
    assert locked.status_code == 403, locked.text
    assert locked.json()["error_code"] == "EXAM_SESSION_ACTIVE"

    async def replies():
        async with SessionLocal() as session:
            return (
                await session.execute(
                    text("SELECT count(*) FROM tutor_messages WHERE tutor_session_id = :s AND sender_role <> 'USER'"),
                    {"s": uuid.UUID(sid)},
                )
            ).scalar_one()

    assert run(replies()) == 0, "the model's reply is never stored or shown once an exam is open"
    stub.prompts.clear()
    again = client.post(f"/api/v1/tutor/sessions/{sid}/messages", headers=anna, json={"message_md": "Gợi ý giúp em"})
    assert again.status_code == 403 and stub.prompts == [], "no model call while an exam is in progress (GATE-08)"
