"""Pha 1.2: a learner opens an invite link, registers (access) and joins the class (classes) with their own token.

* `GET /api/v1/classes/invite/{code}` works with no token and shows the class, its year and the school, never a member;
* `POST /api/v1/auth/register` needs an invite code (or a school that opened registration), creates a LEARNER whose
  e-mail is only a blind index + crypto-shredded PII (F04), returns a JWT, refuses an e-mail that has an account;
* a learner under 16 is created waiting for a parental consent, with no token;
* `POST /api/v1/classes/join-by-code` puts the caller's own membership in the class; a teacher is refused, a code of
  another school answers 409 with that school's slug, a wrong code 404.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.ops.seed_demo import CLASS_NAME, seed_demo
from app.platform.login_throttle import login_throttle
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import tenant_transaction
from tests.test_question_bank_api_db import _login, _make_tenant_with_teacher

PASSWORD = "mat-khau-moi-123"


async def _rows(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).mappings().all()


@pytest.fixture(autouse=True)
def _fresh_throttle():
    """Wrong codes and taken e-mails count as failures per address: start each test from none."""
    login_throttle._by_ip.clear()
    login_throttle._by_email.clear()
    yield
    login_throttle._by_ip.clear()
    login_throttle._by_email.clear()


@pytest.fixture
def world(client):
    seeded = asyncio.run(seed_demo())
    return {"tenant_id": uuid.UUID(seeded["tenant"]["id"]), "class_id": str(seeded["entities"]["class_id"])}


def _register(client, **body):
    payload = {"email": "hs.moi@example.com", "password": PASSWORD, "display_name": "Học sinh Mới", **body}
    return client.post("/api/v1/auth/register", json=payload)


def test_the_invite_page_shows_the_class_and_school_only_with_no_token(client, world):
    response = client.get(f"/api/v1/classes/invite/{CLASS_NAME}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"invite_code", "class_name", "academic_year", "school_name", "tenant_slug"}
    assert (body["class_name"], body["academic_year"], body["tenant_slug"]) == ("Lớp 12A1", "2025-2026", "h2edu-demo")
    missing = client.get("/api/v1/classes/invite/KHONG-CO-MA-NAY")
    assert missing.status_code == 404 and missing.json()["reason"] == "INVITE_NOT_FOUND"


def test_a_learner_registers_from_the_invite_signs_in_and_joins_the_class(client, world):
    made = _register(client, invite_code=CLASS_NAME)
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["roles"] == ["LEARNER"] and body["account_status"] == "ACTIVE" and body["access_token"]
    assert body["tenant_slug"] == "h2edu-demo" and body["invite_class_id"] == world["class_id"]

    # F04: the e-mail is never stored in clear, the PII is encrypted, the password is a bcrypt hash
    users = asyncio.run(
        _rows(
            "SELECT u.password_hash, u.pii_ciphertext_bytea IS NOT NULL AS has_pii, u.email_blind_index "
            "FROM users u WHERE u.id = :u",
            u=uuid.UUID(body["user_id"]),
        )
    )
    # users are read under their own row policy: the owner connection of the test sees the row
    assert users and users[0]["password_hash"].startswith("$2") and users[0]["has_pii"]
    assert "hs.moi@example.com" not in users[0]["email_blind_index"]

    token = {"Authorization": f"Bearer {body['access_token']}"}
    joined = client.post("/api/v1/classes/join-by-code", headers=token, json={"invite_code": CLASS_NAME})
    assert joined.status_code == 200, joined.text
    member = joined.json()
    assert member["class_id"] == world["class_id"] and member["already_member"] is False
    assert member["member"]["membership_id"] == body["membership_id"] and member["member"]["status"] == "ACTIVE"
    again = client.post("/api/v1/classes/join-by-code", headers=token, json={"invite_code": CLASS_NAME})
    assert again.status_code == 200 and again.json()["already_member"] is True

    # the same e-mail cannot register twice, and the account signs in with the password it chose
    assert _register(client, invite_code=CLASS_NAME).json()["reason"] == "EMAIL_TAKEN"
    signed_in = client.post(
        "/api/v1/auth/login", json={"email": "HS.Moi@example.com", "password": PASSWORD, "tenant_slug": "h2edu-demo"}
    )
    assert signed_in.status_code == 200, signed_in.text


def test_registration_needs_an_invite_or_an_open_school_and_an_existing_email_is_refused(client, world):
    assert _register(client).json()["reason"] == "TENANT_REQUIRED"
    assert _register(client, tenant_slug="h2edu-demo").status_code == 403  # the school did not open registration
    assert _register(client, invite_code="SAI-MA").status_code == 404
    weak = _register(client, invite_code=CLASS_NAME, password="123")
    assert weak.status_code == 422 and weak.json()["reason"] == "WEAK_PASSWORD"
    # a seeded teacher's e-mail cannot get a learner account (nor a new password) through registration
    taken = _register(client, invite_code=CLASS_NAME, email="teacher@h2edu.demo")
    assert taken.status_code == 409 and taken.json()["reason"] == "EMAIL_TAKEN"
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "teacher@h2edu.demo", "password": PASSWORD, "tenant_slug": "h2edu-demo"},
        ).status_code
        == 401
    )

    async def open_school() -> None:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
            await session.execute(
                text(
                    "UPDATE tenants SET settings_json = settings_json || '{\"open_registration\": true}' WHERE id = :t"
                ),
                {"t": world["tenant_id"]},
            )

    asyncio.run(open_school())
    opened = _register(client, tenant_slug="h2edu-demo", email="tu.do@example.com")
    assert opened.status_code == 201 and opened.json()["invite_class_id"] is None


def test_a_learner_under_16_waits_for_consent_and_gets_no_token(client, world):
    young = _register(client, invite_code=CLASS_NAME, email="nho@example.com", birth_year=datetime.now(UTC).year - 12)
    assert young.status_code == 201, young.text
    body = young.json()
    assert body["account_status"] == "PENDING_PARENTAL_CONSENT" and body["access_token"] is None
    stored = asyncio.run(
        _rows("SELECT pii_ciphertext_bytea IS NULL AS no_pii FROM users WHERE id = :u", u=uuid.UUID(body["user_id"]))
    )
    assert stored[0]["no_pii"], "no PII of a minor before a consent"


def test_join_by_code_is_for_learners_of_the_same_school(client, world):
    teacher = _login(client, "teacher@h2edu.demo")
    assert (
        client.post("/api/v1/classes/join-by-code", headers=teacher, json={"invite_code": CLASS_NAME}).status_code
        == 403
    )

    asyncio.run(_make_tenant_with_teacher("truong-khac", role="LEARNER", local="hs"))
    other = _login(client, "hs@truong-khac.test", tenant_slug="truong-khac")
    refused = client.post("/api/v1/classes/join-by-code", headers=other, json={"invite_code": CLASS_NAME})
    assert refused.status_code == 409, refused.text
    assert (refused.json()["reason"], refused.json()["tenant_slug"]) == ("INVITE_OTHER_TENANT", "h2edu-demo")

    learner = _login(client, "learner@h2edu.demo")
    wrong = client.post("/api/v1/classes/join-by-code", headers=learner, json={"invite_code": "KHONG-CO"})
    assert wrong.status_code == 404
    assert client.post("/api/v1/classes/join-by-code", json={"invite_code": CLASS_NAME}).status_code == 401
