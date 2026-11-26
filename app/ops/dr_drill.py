"""GATE-10 / RB-11 post-PITR tombstone drill: export the WORM erasure tombstones, replay them on a restored database.

    # 1. before the incident (nightly, as ulp_migrator): copy the certificates out of PostgreSQL to WORM storage
    python -m app.ops.dr_drill export-tombstones --out ./tmp/tombstones.jsonl
    # 2. after a point-in-time restore, against the RESTORED cluster: show what came back (dry-run, writes nothing)
    python -m app.ops.dr_drill reapply --tombstones ./tmp/tombstones.jsonl --database-url <restored DSN>
    # 3. scrub it again, put the certificates back, re-read and attest (exit 0 only when nothing came back)
    python -m app.ops.dr_drill reapply --tombstones ./tmp/tombstones.jsonl --database-url <restored DSN> --apply

Why outside the database: a PITR to a moment before an erasure rolls back `erasure_certificates` together with the
shredded rows, so the database cannot remember what it must forget. The export is a JSON-lines file plus a
`.sha256` sidecar; `reapply` refuses a file whose digest does not match (a truncated or edited tombstone list would
silently resurrect someone).

The scrub is the same as `f04_shred_user_key` (wrapped DEK nulled, key SHREDDED, PII ciphertext and password hash
nulled, blind index randomised, status ANONYMIZED), run directly as the table owner because the restored cluster has
no tenant session to act through. The verdict is `app.ops.pitr_tombstones.reapply_tombstones_after_pitr_restore` on
rows re-read AFTER the scrub: without `--apply` it fails closed.

Offline tooling (`.importlinter` contract `ops-is-offline-tooling`): stdlib, sqlalchemy, `app.config`, `app.ops`.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.ops.pitr_tombstones import (
    ErasureTombstone,
    PitrTombstoneError,
    RestoredSubjectRow,
    reapply_tombstones_after_pitr_restore,
)
from app.ops.v1_reconcile_report import normalize_async_database_url

TOMBSTONE_FORMAT = "ulp.erasure-tombstone.v1"
_TOMBSTONE_FIELDS = (
    "certificate_id",
    "tenant_id",
    "subject_user_id",
    "kms_kek_key_id",
    "primary_db_shredded_at",
    "kms_kek_revoked_at",
    "backup_expiry_guaranteed_at",
    "verification_hash",
)


class DrDrillError(RuntimeError):
    """The drill input cannot be trusted (missing or tampered tombstone file)."""


@dataclass(frozen=True)
class TombstoneRecord:
    certificate_id: str
    tenant_id: str
    subject_user_id: str
    kms_kek_key_id: str
    primary_db_shredded_at: str
    kms_kek_revoked_at: str
    backup_expiry_guaranteed_at: str
    verification_hash: str

    def as_tombstone(self) -> ErasureTombstone:
        return ErasureTombstone(
            tenant_id=self.tenant_id,
            subject_id=self.subject_user_id,
            erased_at=datetime.fromisoformat(self.primary_db_shredded_at),
            certificate_sha256=self.verification_hash,
        )


# --- the WORM file ----------------------------------------------------------------------------------------------


def _sidecar(path: Path) -> Path:
    return path.with_name(path.name + ".sha256")


def write_tombstones(path: Path, records: list[TombstoneRecord]) -> str:
    """Write the JSON-lines file (sorted, one certificate per line) and its `.sha256` sidecar; return the digest."""
    lines = [json.dumps({"format": TOMBSTONE_FORMAT, **vars(r)}, sort_keys=True) for r in records]
    body = ("\n".join(sorted(lines)) + "\n").encode("utf-8") if lines else b""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    digest = hashlib.sha256(body).hexdigest()
    _sidecar(path).write_text(f"{digest}  {path.name}\n", encoding="utf-8", newline="\n")
    return digest


def read_tombstones(path: Path, *, require_digest: bool = True) -> list[TombstoneRecord]:
    """Read and verify the file. Fails closed on a missing/mismatched digest or a malformed line."""
    if not path.is_file():
        raise DrDrillError(f"tombstone file not found: {path}")
    body = path.read_bytes()
    sidecar = _sidecar(path)
    if sidecar.is_file():
        words = sidecar.read_text(encoding="utf-8").split()
        if not words or hashlib.sha256(body).hexdigest() != words[0].lower():
            raise DrDrillError("tombstone file digest does not match its .sha256 sidecar (tampered or truncated)")
    elif require_digest:
        raise DrDrillError(f"missing digest sidecar {sidecar.name}")
    records = []
    for number, line in enumerate(body.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except ValueError as exc:
            raise DrDrillError(f"line {number}: not JSON") from exc
        if not isinstance(data, dict) or data.get("format") != TOMBSTONE_FORMAT:
            raise DrDrillError(f"line {number}: not a {TOMBSTONE_FORMAT} record")
        missing = [f for f in _TOMBSTONE_FIELDS if not isinstance(data.get(f), str) or not data[f]]
        if missing:
            raise DrDrillError(f"line {number}: missing {', '.join(missing)}")
        for field in ("certificate_id", "tenant_id", "subject_user_id"):
            uuid.UUID(data[field])
        for field in ("primary_db_shredded_at", "kms_kek_revoked_at", "backup_expiry_guaranteed_at"):
            datetime.fromisoformat(data[field])
        records.append(TombstoneRecord(**{f: data[f] for f in _TOMBSTONE_FIELDS}))
    return records


# --- database side ------------------------------------------------------------------------------------------------


async def _set_tenant(conn: AsyncConnection, tenant_id: str) -> None:
    await conn.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": tenant_id})


async def export_tombstones(conn: AsyncConnection) -> list[TombstoneRecord]:
    """Every erasure certificate, tenant by tenant (strict tenant RLS on `erasure_certificates`)."""
    tenant_ids = [str(t) for t in (await conn.execute(text("SELECT id FROM tenants ORDER BY id"))).scalars()]
    records: list[TombstoneRecord] = []
    for tenant_id in tenant_ids:
        await _set_tenant(conn, tenant_id)
        rows = await conn.execute(
            text(
                "SELECT id, tenant_id, subject_user_id, kms_kek_key_id, primary_db_shredded_at, kms_kek_revoked_at, "
                "backup_expiry_guaranteed_at, verification_hash FROM erasure_certificates "
                "WHERE tenant_id = CAST(:t AS uuid) ORDER BY id"
            ),
            {"t": tenant_id},
        )
        for row in rows:
            records.append(
                TombstoneRecord(
                    certificate_id=str(row.id),
                    tenant_id=str(row.tenant_id),
                    subject_user_id=str(row.subject_user_id),
                    kms_kek_key_id=str(row.kms_kek_key_id),
                    primary_db_shredded_at=row.primary_db_shredded_at.isoformat(),
                    kms_kek_revoked_at=row.kms_kek_revoked_at.isoformat(),
                    backup_expiry_guaranteed_at=row.backup_expiry_guaranteed_at.isoformat(),
                    verification_hash=str(row.verification_hash).strip(),
                )
            )
    return records


_PII_SQL = """
SELECT u.id::text AS user_id,
       u.pii_ciphertext_bytea IS NOT NULL AS has_pii_ciphertext,
       u.password_hash IS NOT NULL AS has_password_hash,
       u.status <> 'ANONYMIZED' AS not_anonymized,
       COALESCE(k.encrypted_dek_bytea IS NOT NULL, false) AS has_wrapped_dek,
       COALESCE(k.key_status = 'ACTIVE', false) AS key_active
FROM users u LEFT JOIN user_pii_encryption_keys k ON k.user_id = u.id
WHERE u.id = ANY(CAST(:ids AS uuid[]))
"""
_PII_FLAGS = ("has_pii_ciphertext", "has_password_hash", "not_anonymized", "has_wrapped_dek", "key_active")


async def read_subject_rows(conn: AsyncConnection, records: list[TombstoneRecord]) -> list[RestoredSubjectRow]:
    """The restored state of every tombstoned subject (a subject absent from `users` holds no PII)."""
    ids = sorted({r.subject_user_id for r in records})
    found: dict[str, tuple[str, ...]] = {}
    if ids:
        for row in (await conn.execute(text(_PII_SQL), {"ids": ids})).mappings():
            found[row["user_id"]] = tuple(flag for flag in _PII_FLAGS if row[flag])
    return [
        RestoredSubjectRow(
            tenant_id=r.tenant_id,
            subject_id=r.subject_user_id,
            has_active_pii=bool(found.get(r.subject_user_id)),
            pii_fields_present=found.get(r.subject_user_id, ()),
        )
        for r in records
    ]


async def scrub_subject(conn: AsyncConnection, subject_user_id: str) -> None:
    """`f04_shred_user_key` without the tenant-session checks (table owner, restored cluster)."""
    await conn.execute(
        text(
            "UPDATE user_pii_encryption_keys SET encrypted_dek_bytea = NULL, key_status = 'SHREDDED', "
            "shredded_at = COALESCE(shredded_at, NOW()) WHERE user_id = CAST(:u AS uuid)"
        ),
        {"u": subject_user_id},
    )
    await conn.execute(
        text(
            "UPDATE users SET pii_ciphertext_bytea = NULL, password_hash = NULL, pseudonym_handle = 'Anonymized', "
            "status = 'ANONYMIZED', email_blind_index = encode(gen_random_bytes(32), 'hex') "
            "WHERE id = CAST(:u AS uuid) AND (status <> 'ANONYMIZED' OR pii_ciphertext_bytea IS NOT NULL "
            "OR password_hash IS NOT NULL)"
        ),
        {"u": subject_user_id},
    )


async def restore_certificate(conn: AsyncConnection, record: TombstoneRecord) -> bool:
    """Put a certificate the restore rolled back into `erasure_certificates` again. True when it was missing."""
    await _set_tenant(conn, record.tenant_id)
    result = await conn.execute(
        text(
            "INSERT INTO erasure_certificates (id, tenant_id, subject_user_id, kms_kek_key_id, primary_db_shredded_at, "
            "kms_kek_revoked_at, backup_expiry_guaranteed_at, verification_hash) "
            "SELECT CAST(:id AS uuid), CAST(:t AS uuid), CAST(:u AS uuid), :kek, :shred, :revoked, :expiry, :hash "
            "WHERE EXISTS (SELECT 1 FROM tenants WHERE id = CAST(:t AS uuid)) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {
            "id": record.certificate_id,
            "t": record.tenant_id,
            "u": record.subject_user_id,
            "kek": record.kms_kek_key_id,
            "shred": datetime.fromisoformat(record.primary_db_shredded_at),
            "revoked": datetime.fromisoformat(record.kms_kek_revoked_at),
            "expiry": datetime.fromisoformat(record.backup_expiry_guaranteed_at),
            "hash": record.verification_hash,
        },
    )
    return bool(result.rowcount)


async def reapply_erasure_tombstones(
    conn: AsyncConnection, records: list[TombstoneRecord], *, apply: bool
) -> dict[str, Any]:
    """Replay the tombstones on the restored database and attest the result (the caller commits or rolls back)."""
    restored = await read_subject_rows(conn, records)
    resurrected = sorted({row.subject_id for row in restored if row.has_active_pii})
    certificates_restored = 0
    post_scrub = None
    if apply:
        for subject in resurrected:
            await scrub_subject(conn, subject)
        for record in records:
            certificates_restored += int(await restore_certificate(conn, record))
        post_scrub = await read_subject_rows(conn, records)
    verdict = reapply_tombstones_after_pitr_restore(
        restored_rows=restored,
        worm_tombstones=[r.as_tombstone() for r in records],
        post_scrub_rows=post_scrub,
    )
    still = sorted({row.subject_id for row in post_scrub or () if row.has_active_pii})
    return {
        "mode": "apply" if apply else "dry-run",
        "tombstones": len(records),
        "resurrected_subjects": resurrected,
        "resurrected_pii_found": verdict.resurrected_pii_found,
        "scrubbed": len(resurrected) if apply else 0,
        "already_clean": verdict.already_clean_count,
        "certificates_restored": certificates_restored,
        "resurrected_pii_remaining": verdict.resurrected_pii_remaining,
        "still_resurrected_subjects": still,
        "verified_against_post_scrub_rows": verdict.verified_against_post_scrub_rows,
        "passed": verdict.passed,
    }


# --- CLI ------------------------------------------------------------------------------------------------------------


async def _with_connection(database_url: str, work: Any, *, commit: bool) -> Any:
    engine = create_async_engine(normalize_async_database_url(database_url), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            trans = await conn.begin()
            try:
                result = await work(conn)
            except BaseException:
                await trans.rollback()
                raise
            if commit:
                await trans.commit()
            else:
                await trans.rollback()
            return result
    finally:
        await engine.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="GATE-10 post-PITR erasure tombstone drill.")
    sub = parser.add_subparsers(dest="command", required=True)
    ex = sub.add_parser("export-tombstones", help="copy erasure_certificates to a WORM JSON-lines file (+ .sha256)")
    ex.add_argument("--database-url", default=None, help="source cluster (default: Settings().database_url)")
    ex.add_argument("--out", type=Path, required=True)
    ra = sub.add_parser("reapply", help="replay the tombstones on a restored cluster (dry-run unless --apply)")
    ra.add_argument("--database-url", default=None, help="RESTORED cluster (default: Settings().database_url)")
    ra.add_argument("--tombstones", type=Path, required=True)
    ra.add_argument("--apply", action="store_true", help="scrub, restore certificates and commit")
    ra.add_argument("--allow-missing-digest", action="store_true", help="accept a file without its .sha256 sidecar")
    ra.add_argument("--json-out", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    database_url = args.database_url or get_settings().database_url
    if args.command == "export-tombstones":
        records = asyncio.run(_with_connection(database_url, export_tombstones, commit=False))
        digest = write_tombstones(args.out, records)
        print(json.dumps({"tombstones": len(records), "out": str(args.out), "sha256": digest}, indent=2))
        return 0
    try:
        records = read_tombstones(args.tombstones, require_digest=not args.allow_missing_digest)
    except (DrDrillError, ValueError, PitrTombstoneError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    async def work(conn: AsyncConnection) -> dict[str, Any]:
        return await reapply_erasure_tombstones(conn, records, apply=args.apply)

    report = asyncio.run(_with_connection(database_url, work, commit=args.apply))
    text_out = json.dumps(report, indent=2, ensure_ascii=False)
    print(text_out)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text_out, encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
