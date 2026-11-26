# Pha 4 — Runbook DROP 23 bảng V1 legacy

**Ngày soạn:** 2026-11-26 · **Trạng thái:** **ĐÃ SOẠN, CHƯA KÍCH HOẠT.** Migration nháp nằm **ngoài** chuỗi Alembic.
**Căn cứ:** [`PHA3_V1_REMOVAL_INVENTORY.md`](../PHA3_V1_REMOVAL_INVENTORY.md) mục 2 (Pha 4) · [`V1_TO_V11_3_CONSOLIDATION_PLAN.md`](../V1_TO_V11_3_CONSOLIDATION_PLAN.md).

| Tệp | Vai trò |
|---|---|
| [`pha4_drop_v1_legacy_tables.py`](pha4_drop_v1_legacy_tables.py) | Migration nháp, revision `6a7b8c9d0e1f`. Fail-closed: một câu `DROP TABLE … RESTRICT` (không CASCADE), từ chối nếu bảng còn dòng mà chưa có bằng chứng `pg_dump`. Downgrade tạo lại 23 bảng **rỗng** (DDL nhúng sẵn, sinh từ `app/legacy_schema.py` ngày 2026-11-26) kèm grant cũ của `ulp_app_rw`. |
| `tests/test_pha4_drop_draft.py` | Chạy bản nháp trên một DB scratch đã `alembic upgrade head`. Kiểm: từ chối khi còn dòng; DROP đúng 23 bảng, không đụng bảng V11.3; downgrade khôi phục đúng cột và grant; bản nháp không nằm trong chuỗi. |

## 1. Bằng chứng đã có (DB dev, 2026-11-26, chỉ đọc)

| Kiểm tra | Kết quả |
|---|---|
| `python -m app.ops.v1_reconcile_report --phase pha4-check` | FK 0 · view 0 · trigger 0 · function 0 · **Pha 4 Ready: True** |
| FK từ bảng V11.3 trỏ vào bảng V1 / view, rule, trigger, function nhắc tên bảng V1 | 0 / 0 / 0 / 0 |
| Số dòng còn trong bảng V1 | **72**: `categories` 17, `exam_questions` 20, `exams` 3, `legacy_questions` 20, `library_documents` 12 (inventory ngày 17/11 ghi 0) |
| Backfill câu hỏi | 20/20 `legacy_questions` đã có câu V11.3 tương ứng (`stable_code = LEG-<id>`) |
| Backfill `exams`, `library_documents` (từng dòng, tenant `01a1df80-…`) | **3/3** và **12/12** khớp (`row_reconciliation`) |
| Backfill `categories` | chỉ so tổng số (17 → 1.544 taxonomy nodes) |
| `pg_stat_user_tables` (DB dev) | 0 lượt đọc/ghi trên 23 bảng kể từ lần reset thống kê gần nhất |
| ENUM type riêng | Không có (26 cột enum đều `native_enum=False` → CHECK, đi cùng bảng) |
| Grant hiện có | `ulp_app_rw`: `SELECT, INSERT, UPDATE, DELETE` trên 23 bảng; `SELECT, USAGE` trên 13 sequence |

## 2. Sáu bước xác minh bắt buộc trên DB thật (staging rồi production)

Chạy lần lượt, ghi kết quả vào phiếu thay đổi. Chỉ cần **một** bước không đạt là dừng.

1. **Phụ thuộc** — `python -m app.ops.v1_reconcile_report --phase pha4-check --json-out pha4.json` phải ra `passed: true`.
2. **View / trigger / function** — đã gộp trong bước 1. Migration dùng `RESTRICT`, nên một phụ thuộc lọt kiểm tra sẽ làm migration dừng chứ không bị xóa theo.
3. **Backfill + checksum (tự động, 2026-11-26)** — `python -m app.ops.v1_reconcile_report --phase post --tenant-id <tenant đích của run_backfill> --json-out post.json` phải ra `passed: true`.
   Mục `row_reconciliation` đối chiếu **từng dòng** `exams` (assessment theo id tất định của backfill, title, đúng tập câu `LEG-*`) và `library_documents` (content item theo slug, version 1, title, thân markdown, file gốc theo `object_key` + SHA-256 khi V1 có checksum). Một dòng bị backfill bỏ qua (đề không có tiêu đề) cũng là lỗi.
   ⚠️ Phải truyền **đúng tenant đích**: ở DB dev, backfill đã ghi vào tenant `01a1df80-…`; chạy với tenant hệ thống mặc định sẽ báo 0/3, 0/12. Với đúng tenant: **3/3 `exams`, 12/12 `library_documents` khớp**.
   `categories` → `taxonomy_nodes` vẫn chỉ so theo tổng số (17 → 1.544): cần đối chiếu tay hoặc bổ sung trước khi kích hoạt.
4. **`pg_dump` + thử khôi phục** —
   ```bash
   pg_dump -Fc $(printf -- '-t %s ' ai_cache ai_usage answer_keys categories crawl_category_map crawl_runs \
     crawled_questions crawler_sites exam_attempts exam_enrollments exam_questions exam_targets exams import_jobs \
     knowledge_articles knowledge_units legacy_questions legacy_users library_documents library_views \
     question_categories question_target_tags target_curriculum_mappings) -f v1_legacy.dump "$DATABASE_URL"
   sha256sum v1_legacy.dump        # giá trị cho ULP_PHA4_PG_DUMP_SHA256
   pg_restore -l v1_legacy.dump    # và khôi phục thử vào một DB rỗng
   ```
5. **Không còn ai dùng** — `SELECT relname, seq_scan, idx_scan, n_tup_ins, n_tup_upd, n_tup_del, last_seq_scan FROM pg_stat_user_tables WHERE relname = ANY(...)` trên production; mọi lượt truy cập phải có nguồn gốc đã biết (backfill, báo cáo).
6. **Grants trên staging** — sau khi DROP trên staging: `pytest tests/security -q` xanh và `tests/security/verify_rls_hardening.sql` đạt.

## 3. Kích hoạt (một PR riêng, sau khi 6 bước đạt)

1. `git mv docs/architecture/pha4/pha4_drop_v1_legacy_tables.py alembic/versions/6a7b8c9d0e1f_pha4_drop_v1_legacy_tables.py`, sửa `down_revision` thành head lúc đó.
2. Xóa `app/legacy_schema.py` và dòng import của nó trong `app/model_registry.py`. Gỡ `app.legacy_schema` khỏi `.importlinter` (4 danh sách cấm).
3. `app/platform/rls.py`: `LEGACY_TABLES` → `frozenset()` (hoặc xóa, cùng `RLS_EXEMPT_TABLES`). Sửa `tests/test_db_foundation.py`, `tests/test_runtime_role.py`, `app/ops/alembic_schema_audit.py` (`NON_COLLIDING_LEGACY_TABLES`).
4. Gỡ công cụ chỉ phục vụ V1 cùng test của chúng (**chỉ sau** khi đã backfill xong trên **mọi** môi trường):
   - Công cụ: `app/ops/run_backfill.py`, `app/ops/backfill_mapper.py` (nếu không còn ai dùng), `scripts/import_v1_pg_and_s3.py`, `app/ops/migrate_v1_files.py`, các pha `pre`/`post` của `app/ops/v1_reconcile_report.py`.
   - Test: `tests/test_backfill_execution.py`, `tests/test_ops_backfill_mapper.py`, `tests/test_import_v1_pg_and_s3.py`, `tests/test_v1_reconcile_report.py`.
   - Rà lại: các chỗ nhắc bảng legacy trong `tests/test_privacy_db.py`, `tests/test_questions_db.py`, `tests/test_seed_teacher_pilot.py`, `scripts/seed_teacher_pilot.py`, `scripts/orchestrate.py`.
5. Bỏ `tests/test_pha4_drop_draft.py`: migration đã vào chuỗi, nên được `test_alembic_matches_chapter4` / `test_ddl_dry_run` kiểm thay.
6. `alembic upgrade head` (có `ULP_PHA4_PG_DUMP_SHA256` nếu bảng còn dòng) → `alembic check` sạch → `pytest -q`.

## 4. Rollback

- **Trước khi deploy:** revert PR kích hoạt.
- **Sau khi DROP:** `alembic downgrade -1` tạo lại 23 bảng rỗng kèm grant, rồi `pg_restore --data-only -d "$DATABASE_URL" v1_legacy.dump`.
