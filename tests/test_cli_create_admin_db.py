"""`python -m app.cli create-admin`: a TENANT_ADMIN made through the F04 privacy module, who signs in with the API."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

from app import cli
from app.db import SessionLocal
from app.ops.seed_demo import seed_demo


async def _rows(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).mappings().all()


def _q(sql: str, **params):
    return asyncio.run(_rows(sql, **params))


@pytest.fixture
def world(client):
    asyncio.run(seed_demo())
    return client


def _login(client, email: str, password: str, slug: str):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password, "tenant_slug": slug})


def test_create_admin_makes_a_tenant_admin_who_signs_in(world, capsys):
    assert cli.main(["create-admin", "--tenant", "h2edu-demo", "--email", "Moi.Admin@Example.com",
                     "--name", "Quản trị mới", "--password", "mat-khau-manh-123"]) == 0  # fmt: skip
    assert "created in 'h2edu-demo'" in capsys.readouterr().out
    signed_in = _login(world, "moi.admin@example.com", "mat-khau-manh-123", "h2edu-demo")
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["roles"] == ["TENANT_ADMIN"]
    assert signed_in.json()["entitlement_tier"] == "SCHOOL_ENTERPRISE"
    # F04: the e-mail is not stored in clear
    stored = _q(
        "SELECT email_blind_index, pii_ciphertext_bytea IS NOT NULL AS has_pii "
        "FROM users WHERE pseudonym_handle = 'Quản trị mới'"
    )
    assert stored and stored[0]["has_pii"] and "example.com" not in stored[0]["email_blind_index"]
    # the same person again is a conflict, not a second membership
    assert cli.main(["create-admin", "--tenant", "h2edu-demo", "--email", "moi.admin@example.com",
                     "--password", "mat-khau-manh-123"]) == 1  # fmt: skip
    assert "already a member" in capsys.readouterr().err


def test_create_admin_refuses_a_missing_school_a_weak_password_and_a_new_account_without_one(world, capsys):
    assert (
        cli.main(
            ["create-admin", "--tenant", "khong-co", "--email", "a@example.com", "--password", "mat-khau-manh-123"]
        )
        == 1
    )
    assert "pass --tenant-name" in capsys.readouterr().err
    assert cli.main(["create-admin", "--tenant", "h2edu-demo", "--email", "b@example.com", "--password", "123"]) == 1
    assert "ít nhất" in capsys.readouterr().err
    assert cli.main(["create-admin", "--tenant", "h2edu-demo", "--email", "c@example.com"]) == 1  # no tty in the tests
    assert "needs a password" in capsys.readouterr().err
    assert _q("SELECT count(*) AS n FROM memberships WHERE roles @> ARRAY['TENANT_ADMIN']::varchar[]")[0]["n"] == 1, (
        "only the seeded tenant admin: the refused ones left nothing behind"
    )


def test_create_admin_can_create_the_school_and_adds_an_existing_account_to_it(world, capsys):
    args = ["--email", "ad@example.com", "--password", "mat-khau-manh-123"]
    assert cli.main(["create-admin", "--tenant", "Truong-Moi", "--tenant-name", "Trường Mới", *args]) == 0
    assert _login(world, "ad@example.com", "mat-khau-manh-123", "truong-moi").status_code == 200
    # an account of another school keeps its own password and is made admin of a second school
    assert cli.main(["create-admin", "--tenant", "truong-moi", "--email", "teacher@h2edu.demo"]) == 0
    assert "password unchanged" in capsys.readouterr().out
    assert _login(world, "teacher@h2edu.demo", "Demo@12345", "h2edu-demo").status_code == 200
    assert _login(world, "teacher@h2edu.demo", "Demo@12345", "truong-moi").json()["roles"] == ["TENANT_ADMIN"]
