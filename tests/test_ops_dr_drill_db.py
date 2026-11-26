"""GATE-10 drill on PostgreSQL: export WORM tombstones, roll an erased user back (as a PITR would), replay, attest.

The point-in-time restore itself (pg_basebackup + WAL replay on a Patroni cluster) needs the real stack; here its
effect is reproduced on the test database: the erased user's row, key and certificate are put back exactly as they
were before the erasure. Everything after that runs the real `app.ops.dr_drill` code against the real schema.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal
from app.modules.privacy.public import InMemoryKeyEncryptionService, set_key_service
from app.ops import dr_drill
from app.platform.auth_context import mint_hs256_token
from app.platform.models import Tenant

DB_URL = os.environ["DATABASE_URL"]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def keys():
    service = InMemoryKeyEncryptionService()
    previous = set_key_service(service)
    yield service
    set_key_service(previous)


@pytest.fixture
def tenant() -> uuid.UUID:
    async def create():
        async with SessionLocal() as session, session.begin():
            t = Tenant(slug=f"dr-{uuid.uuid4().hex[:8]}", name="DR drill")
            session.add(t)
            await session.flush()
            return t.id

    return run(create())


def _headers(tenant_id, roles, *, user_id=None, membership_id=None):
    token = mint_hs256_token(
        secret=get_settings().secret_key, user_id=user_id or uuid.uuid4(), tenant_id=tenant_id,
        membership_id=membership_id or uuid.uuid4(), roles=roles, issued_at=int(time.time()),
    )  # fmt: skip
    return {"Authorization": f"Bearer {token}"}


def _enroll(client, tenant_id, email) -> str:
    response = client.post(
        "/api/v1/memberships",
        headers=_headers(tenant_id, ["TENANT_ADMIN"]),
        json={"email": email, "birth_year": 1990, "display_name": "Người Thử", "phone": "0901234567"},
    )
    assert response.status_code == 201, response.text
    return response.json()["membership"]["user_id"]


async def _snapshot(user_id: str) -> dict:
    async with SessionLocal() as session:
        user = (
            (
                await session.execute(
                    text(
                        "SELECT pii_ciphertext_bytea, password_hash, pseudonym_handle, status, email_blind_index "
                        "FROM users WHERE id = CAST(:u AS uuid)"
                    ),
                    {"u": user_id},
                )
            )
            .mappings()
            .one()
        )
        key = (
            (
                await session.execute(
                    text(
                        "SELECT encrypted_dek_bytea, key_status FROM user_pii_encryption_keys "
                        "WHERE user_id = CAST(:u AS uuid)"
                    ),
                    {"u": user_id},
                )
            )
            .mappings()
            .one()
        )
    return {**user, **{f"key_{k}": v for k, v in key.items()}}


async def _simulate_pitr(user_id: str, before: dict) -> None:
    """What a restore to a moment before the erasure brings back: the PII, the key, and no certificate."""
    async with SessionLocal() as session, session.begin():
        await session.execute(
            text(
                "UPDATE users SET pii_ciphertext_bytea = :p, password_hash = :h, pseudonym_handle = :n, status = :s, "
                "email_blind_index = :b WHERE id = CAST(:u AS uuid)"
            ),
            {"p": before["pii_ciphertext_bytea"], "h": before["password_hash"], "n": before["pseudonym_handle"],
             "s": before["status"], "b": before["email_blind_index"], "u": user_id},
        )  # fmt: skip
        await session.execute(
            text(
                "UPDATE user_pii_encryption_keys SET encrypted_dek_bytea = :d, key_status = :k, shredded_at = NULL, "
                "backup_retention_expires_at = NULL WHERE user_id = CAST(:u AS uuid)"
            ),
            {"d": before["key_encrypted_dek_bytea"], "k": before["key_key_status"], "u": user_id},
        )
        await session.execute(
            text("DELETE FROM erasure_certificates WHERE subject_user_id = CAST(:u AS uuid)"), {"u": user_id}
        )


async def _certificates(user_id: str) -> int:
    async with SessionLocal() as session:
        return (
            await session.execute(
                text("SELECT count(*) FROM erasure_certificates WHERE subject_user_id = CAST(:u AS uuid)"),
                {"u": user_id},
            )
        ).scalar_one()


def test_post_pitr_drill_scrubs_resurrected_pii_and_restores_the_certificate(client, tenant, tmp_path: Path, capsys):
    erased = _enroll(client, tenant, "xoa.dr@example.com")
    kept = _enroll(client, tenant, "giu.dr@example.com")
    before = run(_snapshot(erased))
    assert before["pii_ciphertext_bytea"] is not None and before["key_key_status"] == "ACTIVE"

    response = client.post(
        "/api/v1/privacy/data-erasure-requests",
        headers=_headers(tenant, ["TENANT_ADMIN"]),
        json={"subject_user_id": erased},
    )
    assert response.status_code == 201, response.text
    certificate = response.json()

    # 1. nightly export to WORM storage
    tombstones = tmp_path / "tombstones.jsonl"
    assert dr_drill.main(["export-tombstones", "--database-url", DB_URL, "--out", str(tombstones)]) == 0
    records = dr_drill.read_tombstones(tombstones)
    assert [(r.subject_user_id, r.verification_hash) for r in records] == [(erased, certificate["verification_hash"])]

    # 2. the restore brings the erased person back
    run(_simulate_pitr(erased, before))
    assert run(_certificates(erased)) == 0
    capsys.readouterr()

    # 3. dry-run: finds the resurrection, writes nothing, fails closed
    assert dr_drill.main(["reapply", "--database-url", DB_URL, "--tombstones", str(tombstones)]) == 1
    dry = json.loads(capsys.readouterr().out)
    assert dry["mode"] == "dry-run" and dry["resurrected_subjects"] == [erased] and dry["passed"] is False
    assert run(_snapshot(erased))["pii_ciphertext_bytea"] is not None  # rolled back

    # 4. apply: scrubbed, certificate back, attested on re-read rows
    out = tmp_path / "drill.json"
    assert (
        dr_drill.main(
            ["reapply", "--database-url", DB_URL, "--tombstones", str(tombstones), "--apply", "--json-out", str(out)]
        )
        == 0
    )
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["passed"] is True and report["verified_against_post_scrub_rows"] is True
    assert report["scrubbed"] == 1 and report["certificates_restored"] == 1
    assert report["resurrected_pii_remaining"] == 0 and report["still_resurrected_subjects"] == []
    after = run(_snapshot(erased))
    assert after["pii_ciphertext_bytea"] is None and after["password_hash"] is None
    assert after["status"] == "ANONYMIZED" and after["key_encrypted_dek_bytea"] is None
    assert after["key_key_status"] == "SHREDDED" and after["email_blind_index"] != before["email_blind_index"]
    assert run(_certificates(erased)) == 1

    # the user who was never erased keeps everything
    assert run(_snapshot(kept))["pii_ciphertext_bytea"] is not None

    # 5. a second replay is idempotent
    capsys.readouterr()
    assert dr_drill.main(["reapply", "--database-url", DB_URL, "--tombstones", str(tombstones), "--apply"]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["passed"] is True and again["scrubbed"] == 0 and again["certificates_restored"] == 0
    assert again["already_clean"] == 1
    assert run(_certificates(erased)) == 1


def test_a_tampered_tombstone_file_is_refused(tmp_path: Path):
    record = dr_drill.TombstoneRecord(
        certificate_id=str(uuid.uuid4()), tenant_id=str(uuid.uuid4()), subject_user_id=str(uuid.uuid4()),
        kms_kek_key_id="vault://transit/keys/user-x", primary_db_shredded_at="2026-11-20T10:00:00+00:00",
        kms_kek_revoked_at="2026-11-20T10:00:00+00:00", backup_expiry_guaranteed_at="2027-02-18T10:00:00+00:00",
        verification_hash="a" * 64,
    )  # fmt: skip
    path = tmp_path / "t.jsonl"
    dr_drill.write_tombstones(path, [record])
    assert dr_drill.read_tombstones(path) == [record]

    path.write_text("", encoding="utf-8")  # truncated: someone would be resurrected silently
    with pytest.raises(dr_drill.DrDrillError, match="digest"):
        dr_drill.read_tombstones(path)
    assert dr_drill.main(["reapply", "--database-url", DB_URL, "--tombstones", str(path)]) == 2

    dr_drill._sidecar(path).unlink()
    with pytest.raises(dr_drill.DrDrillError, match="missing digest"):
        dr_drill.read_tombstones(path)
    assert dr_drill.read_tombstones(path, require_digest=False) == []


def test_malformed_lines_are_refused(tmp_path: Path):
    path = tmp_path / "t.jsonl"
    path.write_text('{"format": "something-else"}\n', encoding="utf-8")
    with pytest.raises(dr_drill.DrDrillError, match="not a ulp.erasure-tombstone.v1"):
        dr_drill.read_tombstones(path, require_digest=False)
