# Hồ sơ Kiểm kê Gỡ bỏ V1 — Pha 3 (`PHA3_V1_REMOVAL_INVENTORY.md`)

**Ngày:** 2026-11-17 · **Nhánh:** `chore/lazy-legacy-routers` · **Trạng thái:** **Đợt 1, 2, 3 ĐÃ GỠ** (mục 4, 6, 7) · crawler theo site **ĐÃ PORT** (mục 5) · **chưa DROP bảng** (Pha 4: đã soạn migration nháp + runbook ngày 2026-11-26, chờ 6 bước xác minh trên DB thật).
**Căn cứ:** [`V1_TO_V11_3_CONSOLIDATION_PLAN.md`](V1_TO_V11_3_CONSOLIDATION_PLAN.md) (Pha 3, Pha 4).

> [!IMPORTANT]
> Mọi con số dưới đây được đo bằng script trên mã nguồn (phân tích `import` bằng `ast`, fixture của từng hàm test,
> grep phụ thuộc), không ước lượng. Đánh giá “đã có test V11.3 tương ứng” (✓ / ◐ / ✗) là đánh giá thủ công theo tên
> hàm và luồng nghiệp vụ — mục ◐ phải được người duyệt xác nhận trước khi gỡ.
>
> ✓ có test V11.3 phủ cùng nghiệp vụ · ◐ phủ một phần (ghi rõ phần thiếu) · ✗ chưa có — **chặn việc gỡ**.

---

## 0. Tóm tắt số liệu

| Hạng mục | Số lượng |
|---|---|
| File test (`tests/**/test_*.py`) | **196** |
| File test có chạm code V1 (import V1 hoặc fixture V1) | **53** |
| → Nhóm A (nghiệp vụ còn giá trị) | **36** |
| → Nhóm B (backfill / migration / tương thích) | **1** (`test_worker_v113.py`) — ngoài 53: 2 file backfill + 4 file V11.3 kiểm việc đổi tên bảng legacy |
| → Nhóm C (logic dùng chung — đổi import) | **6** (+ `tests/conftest.py`, `tests/factories.py`) |
| → Nhóm D (chỉ UI Jinja / router V1) | **9** |
| → Tách theo hàm | **1** (`test_privacy_db.py`: 1 hàm thuộc D, phần còn lại là V11.3) |
| Kiểm tra tổng | 36 + 1 + 6 + 9 + 1 = **53** |
| Khoảng trống chặn gỡ (✗) | **4 cụm nghiệp vụ** (mục 1.5) |

11 file khác bị quét trúng chỉ vì có chuỗi giống URL (`/etc/passwd`, `/a.docx`…) và **không** chạm V1:
`test_crawl_policy_core`, `test_explanations_core`, `test_http_auth`, `test_key_services_unit`, `test_parsers_core`,
`test_platform_file_magic`, `test_platform_seo_schema`, `test_platform_storage_objects`, `test_safe_archive`,
`test_search_db_parity`, `test_sympy_sandbox`.

---

## 1. Phân loại 100% file test chạm V1

### 1.1. Nhóm A — Nghiệp vụ còn giá trị (viết/đối chiếu test V11.3 trước khi gỡ)

| # | Test V1 (số test) | Nghiệp vụ | Test V11.3 tương ứng | Phủ |
|---|---|---|---|---|
| 1 | `test_similar.py` (3) | Sinh đề tương tự, kiểm chứng đáp án | `test_similar_pdf_essay_db.py` | ✓ |
| 2 | `test_import.py` (11) | Nhập hàng loạt Excel/Word/Text + file mẫu | `test_bulk_import_and_audit_db.py` | ✓ |
| 3 | `test_matrix.py` (8) | Đề theo ma trận chủ đề × số câu | `test_teacher_pdf_to_exam_room_db.py` (taxonomy_counts), `test_blueprint_core.py` | ✓ |
| 4 | `test_submit.py` (9) | Nộp bài, chấm, xem lời giải | `test_assembly_delivery_db.py`, `test_grading_e2e_db.py` | ✓ |
| 5 | `test_attempts.py` (11) | Phòng thi, đồng hồ, bài làm | `test_assembly_delivery_db.py`, `test_attempts_autosave_db.py` | ✓ |
| 6 | `test_autosave.py` (6) | Autosave | `test_attempts_autosave_db.py`, `test_autosave_contract.py`, `test_payload_hash_vectors.py` | ✓ |
| 7 | `test_question_types.py` (10) | Các dạng câu & chấm | `test_questions_core.py`, `test_authoring_core.py`, `test_scoring_core.py`, `test_grading_e2e_db.py` | ✓ |
| 8 | `test_library.py` (6) | Đồng bộ Drive → thư viện | `test_drive_auto_ingest_db.py`, `test_sprint10_crawler_drive_gen_db.py` | ✓ |
| 9 | `test_gemini_rotator.py` (3) | Xoay vòng key Gemini | `test_ai_solver.py`, `test_ai_solver_json.py` | ✓ |
| 10 | `test_essay_and_parts.py` (8) | (a) Chấm tự luận AI · (b) **học sinh tự chọn phần thi** | (a) `test_similar_pdf_essay_db.py` ✓ · (b) — | ◐ **(b) ✗** |
| 11 | `test_pdf_rebrand.py` (8) | Xóa watermark/footer GV cũ, gắn logo | `test_bulk_import_and_audit_db.py` (1 ca) | ◐ cần port 7 ca còn lại sang `pdf_typesetter` |
| 12 | `test_library_publish.py` (7) | In đề PDF sạch, tự xuất bản thư viện | `test_similar_pdf_essay_db.py` (in đề), `test_content_db.py` | ◐ “tự xuất bản thư viện” thay bằng publish content — cần chốt |
| 13 | `test_freemium_pro.py` (5) | Giới hạn Free/Pro, preview 2 trang | `test_assets_db.py`, `test_access_core.py`, preview trong `test_bulk_import_and_audit_db.py` | ◐ đối chiếu quota đề/tháng |
| 14 | `test_custom_quiz.py` (6) | Học sinh tự tạo bài luyện | `test_sprint7_learning_practice_db.py`, `test_practice_core.py` | ◐ |
| 15 | `test_report.py` (4) | Báo cáo kết quả (thời gian/câu, chủ đề yếu) | `test_similar_pdf_essay_db.py` (GET grade), `test_dashboard_core.py`, `test_sprint7_kg_dashboard_db.py` | ◐ thời gian từng câu |
| 16 | `test_answer_keys.py` (4) | Nhận diện & ghép file đáp án | `test_pairing_core.py`, `test_dedup_exam_import_db.py` | ◐ |
| 17 | `test_exam_import_keys.py` (9) | Đáp án nằm trong file/khác file | `test_exam_import_core.py`, `test_pdf_import_to_question_bank_db.py` | ◐ |
| 18 | `test_extract_engine.py` (7) | Ghép đề–lời giải, đọc đáp số, phát hiện MathType | `test_pairing_core.py`, `test_pdf_extractor_real_formats.py` | ◐ `docx_has_mathtype_or_shapes` chưa có test |
| 19 | `test_knowledge_targets.py` (5) | Mục tiêu kiến thức, câu HSG theo đơn vị | `test_sprint7_kg_dashboard_db.py`, `test_curriculum.py`, `test_taxonomy_curriculum_api.py` | ◐ |
| 20 | `test_library_split.py` (5) | Tách đề + đáp án trong một file | `test_pairing_core.py` | ◐ |
| 21 | `test_ai_frugal.py` (10) | Tra ngân hàng trước khi gọi AI, cache | `test_teacher_pdf_to_exam_room_db.py` (không giải lại câu đã có), `test_ai_gateway_db.py` | ◐ cache câu trả lời AI |
| 22 | `test_ai_chain.py` (10) | Chuỗi enricher AI có fallback | `test_ai_solver.py` | ◐ |
| 23 | `test_figures.py` (11) | Cắt hình câu hỏi | `test_question_figures_db.py` | ◐ |
| 24 | `test_figure_bands.py` (2) | Dải hình theo câu | `test_question_figures_db.py`, `test_layout_geometry.py` | ◐ |
| 25 | `test_pdf_redaction.py` (20) | Render hình bỏ chữ/nét nhạt | `test_pdf_engine.py` (redact) | ◐ cần chốt V11.3 có cần `render_without_*` không |
| 26 | `test_essay_reading_order.py` (4) | Thứ tự đọc đề tự luận 2 cột | `test_pdf_extractor_real_formats.py` | ◐ |
| 27 | `test_essay_topics.py` (5) | Bỏ tiêu đề chủ đề khỏi câu tự luận | `test_parsers_core.py` | ◐ |
| 28 | `test_local_text.py` (4) | Đọc đề Word/Text không AI | `test_bulk_import_and_audit_db.py`, `test_parsers_core.py` | ◐ |
| 29 | `test_pipeline.py` (14) | Crawler V1: bronze/silver, MathML→LaTeX, admin crawler | `test_crawler_to_question_bank_db.py` (fetch chung) | **✗** adapter theo site + MathML |
| 30 | `test_pipeline_toc.py` (12) | Mục lục VietJack/loigiaihay → chủ đề | — | **✗** |
| 31 | `test_pipeline_sources.py` (4) | Các trang nguồn có phân trang | — | **✗** |
| 32 | `test_sections_ui.py` (10) | Parser trang lớp/môn VietJack | — | **✗** |
| 33 | `test_parser_english.py` (1) | Parser VietJack tiếng Anh | — | **✗** |
| 34 | `test_vietjack_english.py` (1) | Parser VietJack tiếng Anh | — | **✗** |
| 35 | `test_rescue.py` (2) | Cứu câu crawl chờ duyệt (thiếu ảnh/đáp án) | `test_extraction_review_quality_db.py` | ◐ (gắn với quyết định crawler) |
| 36 | `test_harvest.py` (4) | Thu hoạch nguồn mở (OpenTrivia…) | — | ✗ — đề xuất **bỏ** |

### 1.2. Nhóm B — Backfill / migration / tương thích (giữ đến hết Pha 4)

| Test | Lý do giữ |
|---|---|
| `test_backfill_execution.py` | Chạy `app/ops/run_backfill.py` từ bảng legacy sang V11.3 |
| `test_ops_backfill_mapper.py` | Ánh xạ cột legacy → V11.3 |
| `test_worker_v113.py` (phần `legacy_backlog`, 4 test dùng `app.models`) | Worker vẫn xả backlog V1; gỡ cùng các loop V1 ở đợt 2 |
| *V11.3 có nhắc bảng legacy (kiểm đổi tên):* `security/test_alembic_matches_chapter4.py`, `security/test_ddl_dry_run.py`, `test_ops_ddl_rls_audit.py`, `test_runtime_role.py` | Kiểm lại khi viết migration DROP ở Pha 4 |

### 1.3. Nhóm C — Logic dùng chung (đổi import, không đổi nghiệp vụ)

| Test / file | Import V1 hiện tại | Chuyển sang |
|---|---|---|
| `test_auth_login_db.py` | `app.security.hash_password` | `app.platform.passwords` (1 dòng) |
| `test_class_visibility_db.py` | `app.security.hash_password` | `app.platform.passwords` |
| `test_question_bank_api_db.py` | `app.security.hash_password` | `app.platform.passwords` |
| `test_plain_math.py` | `app.pipeline.domain.plain_math`, `use_cases.silver.has_plain_math` | `app/domain/plain_math.py` (hoặc `parsers`) — chỉ nếu giữ crawler theo site |
| `test_subjects_difficulty.py` | `pipeline.domain.subject_of`, `pipeline.use_cases.difficulty`, `app.models` | `app/domain/` + viết lại trên `questions` V11.3 |
| `test_unpack_archive.py` | `app.ai.extract_engine.unpack_archive` | Trùng `drive_sync/internal/safe_archive.py` + `ingestion` → hợp nhất vào `test_safe_archive.py` rồi gỡ |
| **`tests/conftest.py`** | `app.models.User/UserRole`, `app.security.hash_password`; fixture `make_user`, `admin_client`, `admin_csrf` | `app.platform.passwords`; xóa 3 fixture V1 sau khi Nhóm D đi; `db` giữ (dùng chung) |
| **`tests/factories.py`** | `app.application.categories`, `app.models.Category` | Xóa cùng Nhóm A/D dùng nó |

### 1.4. Nhóm D — Chỉ UI Jinja / router V1 (được gỡ sau khi Pha 2 đạt 100%)

| Test (số test) | Màn hình V1 | Thay thế Next.js |
|---|---|---|
| `test_admin.py` (11) | `/admin/categories…` | `/admin/*`, `/studio/*` |
| `test_admin_data.py` (3) | `/admin/data` | `/admin/sources` |
| `test_auth.py` (9) | `/login`, `/register`, `/logout` (cookie `exam_session`) | `/dang-nhap` + `POST /api/v1/auth/login|register` |
| `test_maker.py` (4) | `/teacher/make*` | `/teacher/exam-builder` |
| `test_plans.py` (5) | `/plans`, `/admin/users/*/pro` | Bỏ (dùng `billing` sau) |
| `test_teacher.py` (9) | `/admin/users`, `/teacher` | `/teacher/*`, `/admin/*` |
| `test_storage_and_provenance.py` (6) | `/admin/questions/*`, `/admin/exams/*` | `/studio/questions` |
| `test_ai_import.py` (10) | `/admin/ai-imports*` | `/studio/imports` (`exam_import`) |
| `test_books.py` (2) | Đóng gói sách/tuyển tập | Bỏ (theo Pha 1) |
| `test_privacy_db.py::test_the_legacy_login_still_works` | `/login` legacy | Xóa riêng hàm này, giữ phần còn lại |
| `test_legacy_html_flag.py` | Cờ `LEGACY_HTML_ENABLED` | Xóa ở đợt 3 cùng cờ |

### 1.5. Khoảng trống chặn gỡ (cần quyết định trước Pha 3 đợt 2)

1. **Crawler theo site (VietJack, loigiaihay; MathML → LaTeX, mục lục → chủ đề, phân trang, tiếng Anh)** — 7 file test
   (#29–#35). V11.3 `crawler` chỉ có fetch + trích xuất chung. Phương án: (a) port các parser `app/pipeline/parsers/*`
   + `pipeline/domain/mathml` vào `parsers`/`crawler` dưới dạng adapter; (b) chấp nhận bỏ, chỉ dùng Drive/PDF.
2. **Học sinh tự chọn phần thi** (#10b, quyết định sản phẩm đã ghi nhận từ 2026-11-05) — V11.3 `delivery` chưa có.
3. **Rebrand PDF đủ 8 ca** (#11) — port test, logic đã có ở `app/infrastructure/pdf_typesetter.py`.
4. **Cache câu trả lời AI** (#21) — V1 có `ai_cache`; V11.3 chỉ bỏ qua câu đã có trong ngân hàng.

---

## 2. Danh sách gỡ theo 3 đợt (kèm điều kiện phụ thuộc đã kiểm)

`lint-imports` xác nhận `app/modules`, `app/platform`, `app/infrastructure`, `app/ops`, `app/contracts` **không**
import code V1 (52 contract, 0 broken). Phụ thuộc còn lại nằm ở: `app/main.py`, `app/worker.py`, `app/cli.py`,
`app/config.py`, `app/model_registry.py` (→ `alembic/env.py`), `tests/conftest.py`, `tests/factories.py`,
`docker-compose.yml`.

### Đợt 1 — Router HTML & templates V1
**Gỡ:** `app/routers/` (academic, auth, library, maker, plans, student, teacher, admin/), `app/templates/` (toàn bộ —
template PDF đã chuyển sang `app/infrastructure/templates/exam_pdf.html`), `app/static/`, `app/deps.py`,
`app/templating.py`, `app/scope.py`, `app/plans.py`, `app/services/academic_api.py`; test Nhóm D (trừ
`test_legacy_html_flag.py`); fixture `admin_client`, `admin_csrf`, `make_user` trong `conftest.py`.

**Phải sửa trước (đã kiểm):**
- `app/main.py` import `app.deps` (`LoginRequired`, `SessionDep`, `get_current_user`) và `app.templating` **ở cấp
  module**, không chỉ trong nhánh legacy: handler `LoginRequired`, `html_error_handler` (trang `error.html`) và
  `/health/db` (`SessionDep`) phải chuyển sang JSON/`app.db` trước.
- `app/main.py:160` import `app.routers` trong nhánh `if settings.legacy_html_enabled` → xóa nhánh.
- `app/scope.py`, `app/plans.py` chỉ được `app/routers` + test V1 dùng (V11.3 = 0 tham chiếu).

### Đợt 2 — Pipeline & AI V1
**Gỡ:** `app/application/`, `app/ai/`, `app/pipeline/`, `app/question_import.py`, `app/question_rules.py`,
`app/import_templates.py`, `app/curriculum_data.py`, `app/grades_data.py`, `app/sections_data.py`,
`app/demo_data.py`, `app/text.py`, `app/attempts.py`, `app/domain/question_hash.py`; test Nhóm A ✓ (và ◐ sau khi
được duyệt); test Nhóm C sau khi đổi import.

**Phải sửa trước (đã kiểm):**
- `app/worker.py` import ở cấp module `app.ai.*`, `app.application.*`, `app.attempts`, `app.models`,
  `app.pipeline.adapters.ai_chain` cho 6 loop V1 (`ai_jobs_loop`, `auto_submit_loop`, `essay_grading_loop`, job1/job2
  V1) + `legacy_backlog()` → bỏ các loop V1 (chỉ khi `legacy_backlog()` = rỗng trên DB thật), giữ 4 loop V11.3.
- `app/cli.py`: cả 5 lệnh là V1 — `create-admin` (`app.models.User`, `app.security`) cần bản V11.3 qua
  `privacy.public.enroll_member` (TENANT_ADMIN); `migrate-files`, `repair-latex`, `recrop-figures`, `seed-demo`
  (`app.demo_data`) → bỏ (đã có `app.ops.seed_demo`).
- `app/config.py:120` `effective_soffice_path` gọi `app.ai.extract_engine.find_soffice` (người dùng duy nhất:
  `app/worker.py:209`, loop V1) → bỏ cùng loop, hoặc trỏ sang `parsers.internal.document_converter.find_soffice_executable`.
- `docker-compose.yml` (dev) còn 5 service `python -m app.pipeline scheduler|bronze|silver|dlq|library` → xóa.
  `docker-compose.pilot.yml` và `Dockerfile.worker` chỉ dùng `app.worker` / `app.ops.seed_pilot` → không ảnh hưởng.
- Khoảng trống mục 1.5 phải được chốt (port hoặc bỏ có chủ đích).
- `app/domain/`: **giữ** `latex.py` (`quality`), `k12_curriculum_data.py` (`curriculum`); `question_hash.py` chỉ V1 dùng
  → gỡ; `cross_curriculum_mapper.py`, `difficulty.py`, `k12_curriculum_catalog.py` hiện **0** tham chiếu trong `app/`
  → kiểm test rồi gỡ.

### Đợt 3 — Cờ legacy & ORM V1
**Gỡ:** nhánh `if settings.legacy_html_enabled` trong `app/main.py`, trường `legacy_html_enabled` trong
`app/config.py`, `test_legacy_html_flag.py`, `app/security.py` (chỉ còn re-export + `safe_next_url`/CSRF của router V1),
`app/models.py`.

> [!WARNING]
> **`app/models.py` không thể xóa đơn giản ở Pha 3.** `app/model_registry.py:7` (`from app import models as
> legacy_models`) đưa 23 bảng legacy vào `Base.metadata` mà `alembic/env.py` dùng làm `target_metadata`. Xóa nó thì
> `alembic check` sẽ đề xuất **DROP 23 bảng** — trái quy tắc “không drop dựa trên `alembic check`” của Pha 4.
> Phương án: thay bằng `app/legacy_schema.py` chỉ khai báo `Table` (không ORM, không logic) để metadata giữ nguyên
> đến khi migration DROP của Pha 4 được duyệt; hoặc thêm 23 tên bảng vào `include_object` của `alembic/env.py`.

### Pha 4 (nhắc lại, không thuộc tài liệu này)
DROP 23 bảng legacy chỉ sau đủ 6 bước xác minh của plan (FK, view/trigger/function, backfill + checksum,
`pg_dump` + rollback, `pg_stat_user_tables`, grants trên staging).

---

## 3. Lệnh tái lập số liệu

```bash
# phân loại test (ast): import V1, fixture V1, URL legacy
python scripts/inventory_v1_tests.py . > tests_inventory.json
# không module V11.3 nào import V1
lint-imports
# ai còn import V1 ở runtime
grep -nE "(from|import) app\.(routers|ai|application|pipeline|models|security|attempts|deps|templating)" \
    app/main.py app/worker.py app/cli.py app/config.py app/model_registry.py
```

---

## 4. Nhật ký Đợt 1 (đã thực hiện, 2026-11-17)

Quyết định của người duyệt: crawler theo site **giữ & port**; “học sinh tự chọn phần thi” **bỏ** khỏi phòng thi
chính thức (đã có luồng tự luyện); `app/models.py` → `app/legacy_schema.py` ở Đợt 3; `app/main.py` dọn trước Đợt 1.

**Đã gỡ (`git rm`, khôi phục được bằng git):** `app/routers/`, `app/deps.py`, `app/services/`, `app/static/js`,
`app/static/css`, toàn bộ `app/templates/` **trừ** `pdf/` và `_qtables.html`; test nhóm D `test_admin.py`,
`test_admin_data.py`, `test_auth.py`, `test_maker.py`, `test_plans.py`, `test_teacher.py`,
`test_storage_and_provenance.py`, `test_legacy_html_flag.py`; hàm `test_privacy_db.py::test_the_legacy_login_still_works`;
fixture `admin_client`, `admin_csrf` trong `tests/conftest.py`.

**`app/main.py`:** bỏ `app.deps` / `app.templating`, handler `LoginRequired` (redirect `/login`), trang lỗi HTML
(mọi lỗi giờ là JSON của FastAPI), `SessionMiddleware` (cookie `exam_session`), mount `/static`, nhánh
`if settings.legacy_html_enabled` (router V1); `/health/db` dùng `app.db.SessionLocal`. Còn 183 path OpenAPI, ngoài
`/api/v1` chỉ `/health`, `/health/db`, `/api/time`.

**Điều chỉnh so với kế hoạch (phát hiện khi gỡ, đã kiểm):**
- `app/scope.py`, `app/plans.py`, `app/templating.py` và `app/templates/pdf/*.html` + `_qtables.html` **chuyển sang
  Đợt 2**: `app/attempts.py` → `app.plans`; `app/application/{custom_quiz,paper,teacher_tests,matrix_import}` →
  `app.scope`; `app/application/{exam_pdf,books}` + `pipeline/harvest/anthologies` → `app.templating`; và
  `app/worker.py` import các module đó → xóa ở Đợt 1 sẽ làm worker không khởi động được.
- **Font & logo là tài sản V11.3:** `app/infrastructure/pdf_engine.py` đóng dấu PDF bằng
  `app/static/fonts/DejaVuSans.ttf` → chuyển `app/static/fonts` và `app/static/img` sang **`app/platform/assets/`**
  (`branding.BRAND_ASSETS_DIR`), cập nhật `pdf_engine.DEFAULT_STAMP_FONT` và `tests/test_branding.py`.
- `tests/test_ai_import.py` không thuần UI: giữ 6 test logic pipeline (gỡ cùng `app/ai` ở Đợt 2), chỉ gỡ 4 test qua
  `/admin/ai-imports`.
- Test nhóm A đi qua route HTML V1 (fixture `admin_client` hoặc URL `/attempts`, `/admin/...`) **hỏng khi route mất**:
  gỡ đúng **87 hàm** (danh sách trong lịch sử phiên), giữ các hàm logic thuần làm tham chiếu đến Đợt 2; 5 file còn 0
  test bị gỡ cả file: `test_attempts.py`, `test_autosave.py`, `test_custom_quiz.py`, `test_freemium_pro.py`,
  `test_report.py` (nghiệp vụ đã ✓ ở V11.3, mục 1.1).
- `.importlinter`: bỏ `app.routers` khỏi các danh sách cấm (module không còn); 52 contract vẫn kept.

## 5. Crawler theo site đã port (đóng khoảng trống mục 1.5 #1)

| V1 (`app/pipeline/`) | V11.3 |
|---|---|
| `domain/mathml.py`, `html_content.py`, `plain_math.py` (+ `has_plain_math` của `use_cases/silver.py`) | `app/modules/parsers/internal/web/` (nguyên văn, đổi import) |
| `domain/models.py` (`SiteConfig`, `FollowRule`, `Seed`, `TocRules`, `ParsedPage`, `ParsedQuestion`) | `parsers/internal/web/models.py` (bỏ `RawDocument`/`doc_id` của Bronze/Kafka) |
| `parsers/{vietjack,loigiaihay,hoc247,tuyensinh247}.py` + registry `parsers/base.py` | `parsers/internal/web/sites/` — `opentrivia` **bỏ** |
| `crawl/spider.py` (`_follow`, `_extracted`: mục lục, chương/bài, phân trang, id → URL) | `parsers/internal/web/links.py::discover_links` (lxml, thuần) |
| `configs/sites/*.yaml` + `use_cases/sync_configs.py` | `parsers/internal/web/site_configs.py` (đọc YAML, `adapter_key` = `site_id`) |
| Scrapy runner + Kafka bronze/silver + scheduler | `crawler/internal/crawl_queue.py` + vòng worker `v113_crawl_loop` |
| `use_cases/toc.py` (dựng cây danh mục V1 trong DB) | **không port**: chủ đề do `ai_solver` gắn theo taxonomy V11.3 |

Luồng V11.3: `POST /crawler/sources/{id}/site-crawl` (seed của site hoặc `seed_urls`) → worker: trang **listing** đi qua
`fetch_permitted_page` (DNS ghim + SSRF, robots.txt, nhịp cào theo domain, không theo redirect) → `discover_links` →
ghi fetch cho drift monitor → `enqueue_crawl_job` (kiểm allowlist lại) chỉ URL mới / quá `refresh_days`; trang **detail**
→ `fetch_and_import` đọc bằng adapter, giữ đáp án + lời giải của trang (`RawQuestion.source_solution`), lưu `DRAFT` theo
`rights_status` của nguồn, khử trùng `content_hash`. Câu có ảnh trên trang nguồn **chưa** nhập (báo `HAS_REMOTE_IMAGES`).

Test: `tests/test_web_site_adapters.py` (29 test: fixture & assert nguyên văn của `test_pipeline*.py`,
`test_parser_english.py`, `test_vietjack_english.py`, `test_plain_math.py`; test spider viết lại trên `discover_links`),
`tests/test_site_crawl_db.py` (luồng seed → listing → detail → DRAFT, chống enqueue lặp, phân quyền).
→ Các test V1 #29–#34 và `test_plain_math.py` nay **✓**, gỡ cùng `app/pipeline/` ở Đợt 2.

---

## 6. Nhật ký Đợt 2 (đã thực hiện, 2026-11-17)

**Điều kiện đã kiểm trước khi gỡ:**
- `legacy_backlog()` trên **DB dev** = `False` và mọi bảng legacy có 0 dòng (`import_jobs`, `exam_attempts`,
  `legacy_users`, `legacy_questions`, `exams`, `crawled_questions`, `library_documents`...). **DB pilot/production chưa
  được kiểm** (không truy cập được từ máy phát triển): chạy lại truy vấn này ở đó trước khi deploy bản worker mới.
- `app/cli.py`: `create-admin` viết lại trên V11.3 (`privacy.enroll_member`, role `TENANT_ADMIN`, tạo trường bằng
  `--tenant-name`); 4 lệnh V1 còn lại (`migrate-files`, `repair-latex`, `recrop-figures`, `seed-demo`) bị bỏ.

**Đã gỡ:** `app/application/`, `app/ai/`, `app/pipeline/`, `app/templates/`, `app/scope.py`, `app/plans.py`,
`app/templating.py`, `app/attempts.py`, `app/question_import.py`, `app/question_rules.py`, `app/import_templates.py`,
`app/text.py`, `app/curriculum_data.py`, `app/grades_data.py`, `app/sections_data.py`, `app/demo_data.py`,
`app/domain/{question_hash,difficulty,k12_curriculum_catalog}.py`, 6 script vận hành V1 (`scripts/`), 34 file test V1,
bộ `tests/golden/` (công cụ snapshot + so sánh baseline của bộ đọc V1).

**Giữ lại có chủ đích:** `app/domain/cross_curriculum_mapper.py` (logic thuần, test riêng
`tests/test_cross_curriculum_mapper.py`; chưa có người dùng trong V11.3, chờ quyết định); `universal_ingestor.py` ở thư mục
gốc (chỉ dùng `pdf_engine`, còn 5 test trong `test_pdf_rebrand.py`); `scripts/full_k12_data.py`, `scripts/orchestrate.py`.

**`app/worker.py`:** chỉ còn 5 vòng V11.3 (`v113_expiry_loop`, `outbox_relay_loop`, `v113_essay_loop`,
`v113_audit_loop`, `v113_crawl_loop`); bỏ `legacy_backlog()`, `select_loops(legacy_enabled, backlog)`.
**`docker-compose.yml`:** bỏ 5 service `app.pipeline` và `kafka`, `mongo` (chỉ pipeline dùng) cùng 2 volume.
**`requirements.txt`:** bỏ `scrapy`, `parsel`, `aiokafka`, `pymongo`, `itsdangerous`, `google-genai` (đã kiểm không còn import).
**`app/config.py`:** bỏ `effective_soffice_path`, `kafka_*`, `mongo_*`.

Test đã chuyển thay vì mất: 8 ca rebrand PDF chạy trên `pdf_typesetter` (`test_pdf_rebrand.py`); 29 ca bộ đọc site
(`test_web_site_adapters.py`). Đã **mất không thay thế** (đã được duyệt ở mục 1.5): cache câu trả lời AI (`ai_cache`),
`test_figures`/`test_pdf_redaction` của bộ đọc hình V1 (V11.3 có `test_pdf_engine`, `test_question_figures_db`), harvest
opentrivia, phân loại môn/độ khó của câu cào V1.

## 7. Nhật ký Đợt 3 (đã thực hiện, 2026-11-17)

- **`app/models.py` → `app/legacy_schema.py`**: 23 `sa.Table` thuần (753 dòng, sinh tự động từ metadata cũ). Đối chiếu DDL
  **từng bảng** trước/sau (cột, kiểu, mặc định, PK/FK + hành động, unique, check, index một phần/hnsw/gin, enum): 23/23
  khớp, 0 khác biệt. `alembic check` sạch trên DB dev và DB test. Đối chứng âm tính: metadata **không** có
  `legacy_schema` thì Alembic đề xuất DROP đủ 23 bảng.
- Chỉ `app/model_registry.py` được import `legacy_schema`; `.importlinter` cấm `app.modules`, `app.platform`, `app.ops`,
  `app.contracts` import nó.
- Gỡ cờ `LEGACY_HTML_ENABLED` (`app/config.py`, `docker-compose.pilot.yml`), `app/security.py` (không còn người dùng),
  `scripts/inventory_v1_tests.py` (công cụ kiểm kê dùng một lần).
- **Còn lại cho Pha 4:** `app/legacy_schema.py` + migration DROP 23 bảng (6 bước xác minh của kế hoạch).
  → **2026-11-26: đã soạn, chưa kích hoạt** — xem [`pha4/PHA4_RUNBOOK.md`](pha4/PHA4_RUNBOOK.md). Kiểm lại DB dev: bảng V1
  **không còn rỗng** (72 dòng: `categories` 17, `exam_questions` 20, `exams` 3, `legacy_questions` 20,
  `library_documents` 12; 20/20 câu hỏi đã backfill `LEG-*`), `pha4-check` đạt (0 FK/view/trigger/function).
- **Cấu hình có thể thừa, chưa gỡ (cần bạn duyệt):** `session_https_only`, `session_max_age_seconds` (không còn cookie
  phiên; nhưng validator production còn đụng `session_https_only`), `gemini_extract_models`, `gemini_extract_thinking`,
  `soffice_path`, `crawler_configs_dir`, `drive_configs_dir`, `free_exams_per_day`, `free_docs_per_day`,
  `crawler_user_agent`, `gemini_embedding_model`, `semantic_duplicate_threshold`, `openrouter_vision_models`,
  `openrouter_min_interval`, `ai_daily_limits`, `ai_batch_sizes`; `clamav_host/port` chỉ được dò bằng grep tên trường
  nên chưa chắc đã thừa.
