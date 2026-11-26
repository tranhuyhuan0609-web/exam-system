# GATE-09 / GATE-10 — Checklist nghiệm thu (SBOM CycloneDX & Diễn tập DR)

Nguồn chuẩn: `docs/architecture/platform_manifest.yaml` (GATE-09, GATE-10, target Sprint 14).
Chương 9: không gate nào được VERIFIED bằng bằng chứng tổng hợp. Các lệnh dưới đây chạy được cục bộ (đạt mức
TESTED); VERIFIED cần chạy trên hạ tầng thật và đính kèm kết quả.

## GATE-09 — OSS SBOM & giấy phép (phần kỹ thuật)

| # | Bước | Lệnh / bằng chứng | Cục bộ | Thật |
|---|------|-------------------|--------|------|
| 9.1 | Xuất SBOM CycloneDX 1.5 backend + frontend | `python -m app.ops.sbom_export --out dist/sbom` → `backend.cdx.json`, `frontend.cdx.json`, `sbom-summary.json` | ✅ | CI job `test` chạy bước này và tải lên artifact `sbom-cyclonedx` |
| 9.2 | Backend dùng `cyclonedx-py` khi có (`pip install cyclonedx-bom`), không thì bộ sinh built-in theo closure của `requirements.txt` | `--backend-tool auto\|cyclonedx-py\|builtin` | ✅ | ✅ |
| 9.3 | Frontend dùng `npm sbom --package-lock-only --omit dev` (chỉ đọc lockfile, không ghi vào `frontend/`); không có npm thì đọc `package-lock.json` | `--frontend-tool auto\|npm\|builtin` | ✅ | ✅ |
| 9.4 | Audit ADR-010: AGPL/SSPL & `pymupdf`/`fitz` chặn phát hành (exit 1) | tự chạy trong 9.1; `tests/test_ops_sbom_export.py`, `tests/test_ops_sbom_license_audit.py` | ✅ | ✅ |
| 9.5 | Rà soát pháp lý các cảnh báo GPL/LGPL (vd. `@img/sharp-libvips-*` LGPL-3.0) | danh sách `warnings` trong `sbom-summary.json` | — | Legal ký |
| 9.6 | DPIA/DPA đã ký, Vault Transit erasure trên Vault thật, báo cáo pentest ngoài | hồ sơ pháp lý / báo cáo | — | ❌ chưa có |

## GATE-10 — DR, Patroni strict quorum & diễn tập tombstone sau PITR

| # | Bước | Lệnh / bằng chứng | Cục bộ | Thật |
|---|------|-------------------|--------|------|
| 10.1 | Hằng đêm: xuất `erasure_certificates` ra file WORM (JSONL + `.sha256`), chạy bằng `ulp_migrator` | `python -m app.ops.dr_drill export-tombstones --out <worm>/tombstones.jsonl` | ✅ | lưu S3 Object Lock |
| 10.2 | PITR cụm song song về thời điểm trước sự cố (pg_basebackup + WAL) | runbook RB-11 | giả lập trong test | ❌ cần Patroni |
| 10.3 | Dry-run trên cụm đã khôi phục: liệt kê người dùng "sống lại" PII (không ghi gì, exit 1) | `python -m app.ops.dr_drill reapply --tombstones <file> --database-url <restored>` | ✅ | |
| 10.4 | Áp dụng: scrub lại (giống `f04_shred_user_key`), khôi phục chứng chỉ, đọc lại và chứng thực (exit 0 khi sạch) | thêm `--apply --json-out drill.json` | ✅ | |
| 10.5 | File tombstone bị sửa/cắt cụt → từ chối (exit 2) | `tests/test_ops_dr_drill_db.py` | ✅ | |
| 10.6 | Patroni `synchronous_mode_strict`, `synchronous_commit ∈ {on, remote_apply}`, RTO failover < 30 s, RTO PITR < 120 phút | `evaluate_patroni_quorum_config` (`tests/test_ops_pitr_tombstones.py`) + số đo thật | logic ✅ | ❌ cần cụm thật |

Ghi chú test `tests/test_ops_dr_drill_db.py`: bước PITR được tái hiện bằng cách đưa hàng `users`,
`user_pii_encryption_keys` và `erasure_certificates` về đúng trạng thái trước khi xóa; mọi bước còn lại chạy code
thật trên schema thật (migrations, RLS, trigger).
