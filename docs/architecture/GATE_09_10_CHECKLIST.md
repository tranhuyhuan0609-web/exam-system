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

## Staging Linux — một bộ lệnh dựng stack và chạy bằng chứng `GATE-05` / `GATE-06b` / `GATE-08` / `GATE-10`

Stack = `docker-compose.pilot.yml` + `docker-compose.vault.yml` (Vault Transit thật) + `docker-compose.staging.yml`
(clamd, `TRUSTED_PROXIES`, tắt demo fallback). Máy Linux x86_64, Docker Compose ≥ 2.24 (overlay dùng `env_file: !override .env.staging`), DNS của `PILOT_DOMAIN` đã trỏ về máy.

### Profile biến môi trường (`.env.staging`, không commit)

| Biến | Giá trị Staging | Vì sao |
|------|-----------------|--------|
| `APP_ENV` | `staging` (overlay đặt sẵn) | không phải dev/test ⇒ `Settings` bật mọi chốt chặn production |
| `CLAMAV_MODE` | **`clamd`** (overlay đặt sẵn) | chế độ *bắt buộc quét*. **Không có giá trị `enforce`**: `app/config.py` chỉ nhận `clamd`/`disabled` và từ chối `disabled` ngoài dev/test — đặt `enforce` thì API không khởi động |
| `CLAMAV_HOST` / `CLAMAV_PORT` | `clamav` / `3310` (overlay) | pilot không chạy clamd ⇒ mọi upload fail-closed; overlay thêm dịch vụ `clamav` |
| `STAGING_TRUSTED_PROXIES` | CIDR của reverse proxy / LB trước API (mặc định `172.16.0.0/12`, mạng Docker) | API chỉ đọc `X-Forwarded-For` khi peer nằm trong dải này (`app/platform/client_ip.py`) |
| `NEXT_PUBLIC_ALLOW_DEMO_FALLBACK` | `false` (overlay, container `frontend`) | không bao giờ hiện payload `DEMO_*` |
| `KEY_SERVICE_BACKEND` / `VAULT_TOKEN` | `vault` / token chính sách `ulp-transit` | crypto-shredding thật (GATE-09) |
| `POSTGRES_PASSWORD`, `RUNTIME_DB_PASSWORD`, `SECRET_KEY`, `PII_MASTER_KEY`, `PILOT_DOMAIN`, `GEMINI_*` | như `.env.pilot.example` | |

Lưu ý `NEXT_PUBLIC_*`: Next.js nhúng giá trị lúc `next build`; `frontend/Dockerfile` chưa khai báo `ARG` cho biến này nên
bundle phía trình duyệt dựa vào `NODE_ENV=production` của `next build` (`runtime-mode.ts` trả `false`). Kiểm chứng ở bước 4.

### Lệnh

```bash
# 0. cấu hình
cp .env.pilot.example .env.staging          # điền đủ; thêm VAULT_TOKEN= (bước 2) và STAGING_TRUSTED_PROXIES=
export COMPOSE_FILE=docker-compose.pilot.yml:docker-compose.vault.yml:docker-compose.staging.yml
C="docker compose --env-file .env.staging"

# 1. Vault trước (khởi tạo / unseal / transit / token: docs/pilot/PRODUCTION_HARDENING.md, mục Vault)
$C up -d vault
# 2. ghi VAULT_TOKEN vào .env.staging, rồi dựng toàn bộ (clamav cần ~5 phút tải chữ ký lần đầu)
$C up -d --build
$C ps                                       # clamav healthy, migration exited 0, app/worker/frontend/caddy up
$C --profile tools run --rm seed            # tài khoản + đề mẫu
$C exec app python -m app.cli seed-language --apply   # bộ thẻ EN_THPT / IELTS / TOEIC công khai (idempotent)

# 3. chốt cấu hình đang chạy
$C exec app python -c "from app.config import Settings as S; s=S(); print(s.app_env, s.clamav_mode, s.clamav_host, s.trusted_proxies, s.key_service_backend)"
# 4. bundle frontend không còn nhánh demo bật
$C exec frontend sh -c 'grep -rl "NEXT_PUBLIC_ALLOW_DEMO_FALLBACK" .next/static || echo "inlined: OK"'

# 5. bằng chứng (SHA = git rev-parse --short HEAD; thư mục artifacts/release-gates/$SHA/)
SHA=$(git rev-parse --short HEAD); OUT=artifacts/release-gates/$SHA; mkdir -p $OUT
python -m app.ops.release_readiness --run-tests --run-checks --write $OUT/release-readiness.md
```

Các lệnh của từng cổng (GATE-05 k6 5.000 CCU, GATE-06b 41 đề S3, GATE-08 SymPy rlimit POSIX, GATE-10 Patroni failover +
tombstone) được in ở mục **"Runs left for Linux Staging"** của `release-readiness.md` (nguồn: `STAGING_COMMANDS` trong
`app/ops/release_readiness.py`), để báo cáo và runbook không lệch nhau. GATE-10 failover cần cụm Patroni thật (3 nút,
`synchronous_mode_strict`); stack compose ở trên là một nút PostgreSQL nên **không** thay được bước đó.
