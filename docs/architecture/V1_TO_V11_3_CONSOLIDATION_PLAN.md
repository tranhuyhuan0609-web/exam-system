# Kế hoạch Hợp nhất V1 → V11.3 & Dọn Code Legacy (`V1_TO_V11_3_CONSOLIDATION_PLAN.md`)

**Trạng thái:** Bản hợp đồng triển khai chính thức (chờ phê duyệt từng Pha trước khi xóa code/schema)  
**Ngày lập:** 2026-11-17  
**Kiến trúc đích:** **V11.3** (`FastAPI /api/v1` + `Next.js :3000` + JWT Bearer + PostgreSQL RLS theo `tenant_id`).  
**Vai trò của V1:** Nguồn kế thừa nghiệp vụ & dữ liệu cũ; **không còn là một ứng dụng chạy song song** sau khi Pilot được nghiệm thu ở Pha 2.

> [!IMPORTANT]
> **Quy tắc bắt buộc đối với mọi Agent (Claude / Gemini) thực thi tài liệu này:**
> 1. **Không tự ý xóa module, file hay test V1** khi chưa đạt cổng nghiệm thu của Pha 2.
> 2. **Không drop bảng DB chỉ dựa trên việc xóa `app/models.py` hay kết quả `alembic check`** — phải qua đủ 6 bước xác minh của Pha 4.
> 3. **Mọi thay đổi module V11.3 phải giữ `lint-imports` (`0 broken` theo `.importlinter`)**; không được import ngược vào `app/routers/`, `app/ai/`, `app/application/`, `app/pipeline/`, `app/models.py`.

---

## 1. Phạm vi & Những gì đã xác minh độc lập (Baseline Audit Fact Sheet)

Các số liệu dưới đây được kiểm tra trực tiếp trên nhánh hiện tại:
* **Frontend (`frontend/src/`):** Toàn bộ request tới backend đều đi qua `/api/v1/*` hoặc `/api/time` (qua proxy [route.ts](file:///c:/Gitrepos/exam-gemini/frontend/src/app/api/v1/%5B...path%5D/route.ts) → [backend-proxy.ts](file:///c:/Gitrepos/exam-gemini/frontend/src/lib/backend-proxy.ts)); tìm kiếm tĩnh không thấy endpoint legacy `/api/(?!v1/|time)`. Tuy nhiên, **chưa kiểm chứng runtime E2E đầy đủ 100% flow trên trình duyệt khi `LEGACY_HTML_ENABLED=false`**.
* **Cấu hình Pilot ([docker-compose.pilot.yml](file:///c:/Gitrepos/exam-gemini/docker-compose.pilot.yml#L24)):** Đã đặt sẵn `LEGACY_HTML_ENABLED: "false"`.
* **Phụ thuộc V11.3 → V1:** Các thư mục `app/modules/*`, `app/infrastructure/*`, `app/platform/*` **không import** `app.routers`, `app.ai`, `app.application`, `app.pipeline`, `app.models`. Ngoại lệ duy nhất nằm ở `app/ops/seed_demo.py` & `app/ops/seed_pilot.py` (dùng `hash_password` từ `app/security.py`), và `app/cli.py` (vẫn import `app.models`, `app.security`, `app.ai.*`).
* **Các mục cần tiếp tục kiểm kê sâu ở Pha 0:** Chưa rà soát thủ công toàn bộ 47 module V11.3 từng dòng và toàn bộ 43 file test đang khớp import `app.routers`/`app.ai`/`app.application`/`app.pipeline` — đây là nhiệm vụ cụ thể của **Pha 0** và **Pha 3**.

---

## 2. Phân định Trách nhiệm Module V11.3 (Domain Boundaries)

Để tránh dồn trách nhiệm sai chỗ (đặc biệt là biến `privacy` thành module quản lý tài khoản), áp dụng ranh giới sau:

| Module V11.3 | Trách nhiệm duy nhất (Single Responsibility) | Không được làm |
|---|---|---|
| `access` | Đăng ký tài khoản (`register`), đăng nhập (`/auth/login`), xác thực JWT (`/auth/me`), gán/đọc role & permission (`roles`, `permissions`), clock (`/time`) | Lưu dữ liệu PII thô (ủy quyền qua `privacy.public`), xử lý thanh toán, logic lớp học |
| `classes` | Tạo/quản lý lớp học, phát hành & kiểm tra `invite_code`, cho học sinh xác nhận tham gia lớp (`join-by-code`), danh sách thành viên lớp | Tự tạo user/password hoặc tự mint JWT |
| `privacy` | Lưu danh tính PII theo crypto-shredding (`bind_user`, `enroll_member`), ghi nhận đồng ý xử lý dữ liệu/phụ huynh (`record_parental_consent`), xóa dữ liệu (`erase_user`) | Mở endpoint public `/register` hay quản lý auth/login/invite |
| `billing` | Danh mục gói dịch vụ (`subscription_plans`), webhook thanh toán, cấp/kiểm tra quota & entitlement (`FREE`, `STUDENT_PRO`, `TEACHER_PRO`, `SCHOOL_ENTERPRISE`) | Quản lý role nghiệp vụ lớp học hay xác thực phiên |

### Luồng chuẩn Học sinh tự đăng ký & Tham gia lớp qua link mời

```text
Học sinh mở link mời
        |
        v
Next.js: /lop-hoc/tham-gia/[invite_code]
        |
        v
GET /api/v1/classes/invite/{invite_code}   (chỉ trả tên lớp, tên GV ẩn danh/môn học tối thiểu; không lộ roster)
        |
        v
Học sinh chọn "Đăng ký tài khoản mới" hoặc "Đăng nhập"
        |
        ├──> POST /api/v1/auth/register    (module `access` -> gọi `privacy.public` tạo user + membership role LEARNER, trả JWT)
        └──> POST /api/v1/auth/login       (module `access`, trả JWT)
        |
        v
POST /api/v1/classes/join-by-code          (module `classes`, dùng JWT vừa nhận + invite_code)
        |
        v
Gán membership vào class_members -> Chuyển thẳng vào / hoặc /phong-thi nếu lớp đang có bài giao
```

---

## 3. Mapping Chi tiết Tính năng V1 → V11.3

| # | Tính năng | Nguồn V1 | Đích V11.3 (Backend + Frontend) | API / Schema / DB Đích | Trạng thái & Hành động |
|---|---|---|---|---|---|
| 1 | Ngân hàng câu hỏi & versioning | `app/routers/admin/questions.py`, `app/models.py` (`legacy_questions`) | `questions` + `quality` + `dedup` + `review`<br>UI: `/studio/questions` | `/api/v1/questions*`<br>Tables: `questions`, `question_versions`, `question_version_answers` | **Đã xong** (kiểm chứng ở Pha 2) |
| 2 | Upload tách đề PDF / DOCX / Ảnh & BBox | `app/ai/universal_ingestor.py`, `app/routers/admin/ai_imports.py` | `ingestion` + `parsers` + `layout` + `exam_import`<br>UI: `/studio/imports`, `/studio/imports/[run_id]/review` | `/api/v1/documents*`, `/api/v1/imports*`, `/api/v1/exam-imports*`<br>Tables: `assets`, `document_versions`, `extraction_runs`, `exam_import_sessions` | **Đã xong**, tiếp tục test độ chính xác ở Pha 2 |
| 3 | Cây kiến thức 4 cấp & Học liệu VietJack | `app/models.py` (`categories`, `knowledge_units`, `knowledge_articles`), `app/routers/library.py` | `taxonomy` + `curriculum` + `content` + `knowledge_graph`<br>UI: `/hoc-lieu/[slug]`, `/studio/content/[id]` | `/api/v1/taxonomy/*`, `/api/v1/content*`<br>Tables: `taxonomy_nodes`, `content_items`, `content_versions`, `content_blocks` | **Đã có lõi**; cần khóa quyền ghi `TEACHER` |
| 4 | Tạo đề theo Ma trận & Upload đề GV | `app/routers/maker.py` (matrix), `app/routers/teacher.py` | `assembly` (`pool-summary`, `assemble`, `from-pdf`)<br>UI: `/teacher/exam-builder` | `GET /api/v1/assessments/pool-summary`, `POST /api/v1/assessments/{id}/assemble`, `POST /api/v1/teacher/assessments/from-pdf`<br>Tables: `assessments`, `assessment_versions` | **Đã xong UI + API**; cần tách AI khỏi DB transaction |
| 5 | **Xuất PDF sạch, Rebrand & Preview 2 trang** | `app/application/exam_pdf.py`, `app/application/pdf_preview.py`, `app/templates/pdf/*.html` | `app/infrastructure/pdf_typesetter.py` + `delivery` / `content`<br>UI: nút tải PDF ở `/teacher/exam-builder`, `/hoc-lieu/[slug]` | `GET /api/v1/assessments/{id}/pdf`, `GET /api/v1/content/{id}/preview.pdf`<br>Tích hợp xóa header/SĐT GV cũ + đóng logo khi xuất bản | **Port & Nâng cấp → Pha 1.1** |
| 6 | **Học sinh tự đăng ký & Join lớp qua link** | `app/routers/auth.py` (`/register`), `app/routers/teacher.py` (`/k/{token}`) | `access` (`/auth/register`) + `classes` (`invite/{code}`, `join-by-code`)<br>UI: `/dang-nhap` (tab Đăng ký), `/lop-hoc/tham-gia/[invite_code]` | `POST /api/v1/auth/register`, `GET /api/v1/classes/invite/{invite_code}`, `POST /api/v1/classes/join-by-code`<br>Tables: `users`, `memberships`, `classes`, `class_members` | **Port & Nâng cấp → Pha 1.2** |
| 7 | **Workflow sinh đề tương tự (`SIMILAR`)** | `app/routers/maker.py` (`/teacher/make/similar*`), `app/application/similar.py` | `parsers` + `generation` + `assembly` + `dedup` + `quality`<br>UI: Tab 3 trên `/teacher/exam-builder` | Xem thiết kế workflow 9 bước ở mục 4.3 bên dưới<br>Tables: `ai_generation_requests`, `questions`, `assessments` | **Port & Nâng cấp → Pha 1.3** |
| 8 | Phòng thi, Autosave & **Tự luyện sau nộp** | `app/routers/student.py` (`/practice`), `app/attempts.py`, `app/static/js/attempt.js` | `delivery` + `attempts` + `grading` + `practice` + `error_notebook`<br>UI: `/phong-thi/[attempt_id]`, nút *"Luyện phần yếu"* | `/api/v1/exam-sessions/start`, `/api/v1/attempts/*`, `POST /api/v1/practice-sessions`<br>Tables: `exam_attempts`, `attempt_responses`, `grades` | **Lõi đã xong**; nối nút Tự luyện → **Pha 1.7** |
| 9 | Lớp học, Sổ điểm & Xuất kết quả | `app/routers/teacher.py` (`results.xlsx`) | `classes` + `assignments` + `gradebook` + `teacher_copilot`<br>UI: `/teacher/classes/[id]` | `/api/v1/classes/*`, `/api/v1/assignments*`, `/api/v1/classes/{id}/gradebook/export` (CSV) | **Giữ CSV V11.3 · Bỏ `.xlsx` V1** |
| 10 | Crawler & Google Drive Sync | `app/pipeline/*`, `app/routers/admin/crawler.py` | `crawler` + `drive_sync`<br>UI: `/admin/sources` | `/api/v1/crawler/sources*`, `/api/v1/drive/connections*` | **Đã xong**, tách AI khỏi DB transaction |
| 11 | **Chấm tự luận bằng AI (`ESSAY`)** | `app/application/essay_grading.py`, `app/ai/provider.py:404` | `grading` + `ai_solver` + worker outbox (`attempt.submitted`)<br>UI: báo cáo tự luận trên `/phong-thi/[attempt_id]` & `/teacher/classes/[id]` | Worker async ngoài DB tx chấm câu `ESSAY` theo `answer_schema.rubric` + ghi `grade` revision (GV vẫn override được) | **Port & Nâng cấp → Pha 1.4** |
| 12 | **Job 1 Healer & Double-Blind Job 2** | `app/ai/background_audit_jobs.py`, `app/worker.py` (`job1`, `job2`) | `quality` + `ai_solver` + `review` + outbox worker | Lọc local regex miễn phí trước + giải độc lập vòng 2 → đồng thuận đánh dấu `VERIFIED`, lệch đẩy sang `review` | **Port & Nâng cấp → Pha 1.5** |
| 13 | **Tự tách Lý thuyết 4 block kiểu VietJack** | `app/pipeline/domain/study_guide_parser.py` | `parsers` + `content` + `drive_sync/auto_ingest.py` | Tách file chuyên đề sang 4 block (`THEORY_SUMMARY`, `FORMULA_BOX`, `METHOD_GUIDE`, `NOTES_TIPS`) | **Port & Nâng cấp → Pha 1.6** |
| 14 | **Import hàng loạt file mẫu Excel `.xlsx` / `.docx` / `.txt`** | `app/question_import.py`, `app/import_templates.py`, `app/routers/admin/imports.py` | `parsers` + `questions` (`ingest_question` + `dedup`)<br>UI: Tab nhập Excel/Text trên `/studio/imports` | `GET /api/v1/questions/bulk-import/template.{xlsx,docx,txt}`, `POST /api/v1/questions/bulk-import/preview`, `POST /api/v1/questions/bulk-import/confirm` | **Port & Nâng cấp → Pha 1.8** (0đ AI token, tối đa 500 câu) |
| 15 | Admin UI cấp Pro tay (`/plans`, `/admin/users/*/pro`), `/academic`, `books.py` | `app/routers/plans.py`, `users.py`, `academic.py`, `app/application/books.py` | — | Không port (dùng `billing` sau này) | **Bỏ hoàn toàn khi xóa V1** |

---

## 4. Thiết kế Chi tiết các Hạng mục Trọng yếu

### 4.1. Kiểm kê Pha 0 (Bắt buộc trước khi sửa tính năng)
1. **Cấu hình & Router:** Kiểm tra chạy thử toàn bộ Next.js `:3000` khi Backend `:8000` đặt `LEGACY_HTML_ENABLED=false` (và worker đặt `LEGACY_HTML_ENABLED=false`).
2. **Kiểm kê API Frontend:** Xác nhận 100% network calls từ mọi route trong `frontend/src/app/*` đều đi `/api/v1/*` và `/api/time`, không có redirect nào trỏ tới `/login` (legacy Jinja) hay `/teacher` (legacy Jinja).
3. **Kiểm kê Worker / CLI / Ops / Seed:**
   * `app/worker.py`: Kiểm tra `select_loops(legacy_enabled=False, backlog=False)` chỉ chạy `v113_expiry_loop` và `outbox_relay_loop`. Ghi nhận các job legacy hiện có trong `import_jobs` (nếu DB dev/staging còn backlog).
   * `app/cli.py`: Lập danh sách lệnh CLI đang dùng `app.models` / `app.security` / `app.ai.*` (dòng 14–156) để chuyển hoặc đánh dấu deprecated.
   * `app/ops/seed_demo.py` & `app/ops/seed_pilot.py`: Tách hàm `hash_password`, `verify_password`, `normalize_email`, `password_problem` sang `app/platform/passwords.py` (không import `app/security.py` từ `app/ops/`).
4. **Baseline Test Report:** Chạy và lưu log kết quả chuẩn của `ruff check .`, `lint-imports`, `alembic check`, `pytest -q` (tuần tự), `npm run typecheck`, `npm test`.

### 4.2. Thiết kế Pha 1.1 — PDF sạch & Preview 2 trang
* **Nguồn kế thừa:** `app/application/exam_pdf.py` (Playwright HTML → A4 PDF với KaTeX), `app/application/pdf_preview.py` (`slice_pdf_preview` giữ tối đa 2 trang + đóng watermark xem thử qua `PDFEngineAdapter`).
* **Thiết kế V11.3:**
  * Chuyển hàm pure/engine render & slice vào `app/infrastructure/pdf_typesetter.py` (chỉ phụ thuộc `app.infrastructure.pdf_engine` & `playwright`, không phụ thuộc ORM V1).
  * `delivery` / `assembly`: thêm `GET /api/v1/assessments/{assessment_id}/pdf?include_solutions=false` (chỉ `TEACHER` / `ADMIN` sở hữu hoặc thành viên được phép, không trả đáp án nếu học sinh chưa nộp bài). Lưu cache artifact hoặc render từ `AssessmentVersion.structure_snapshot` (bảo đảm **Zero Answer Leak**).
  * `content`: khi xuất bản tài liệu PDF có `access_tier != "FREE"`, tự động tạo bản xem thử 2 trang lưu vào storage (`preview_pdf_url`), chặn trả URL bản gốc cho tài khoản `FREE`.
  * **Frontend:** Thêm nút *"Tải đề PDF sạch (In lớp)"* trong `/teacher/exam-builder` và nút tải bản xem thử 2 trang ở `/hoc-lieu/[slug]`.

### 4.3. Thiết kế Pha 1.3 — Workflow `SIMILAR` (Giữ Cấu trúc Đề gốc)

Tuyệt đối **không** làm theo kiểu gửi cả đề cho AI rồi sinh bừa N câu hỏi. Phải tuân thủ pipeline 9 bước bảo toàn cấu trúc:

```text
[1] Giáo viên upload đề gốc (.pdf / .docx) trên Tab 3 "/teacher/exam-builder"
        |
        v
[2] Parse đề & đáp án: dùng `parsers` (`extract_pdf_exam_structure` / `document_converter`)
        |
        v
[3] Chuẩn hóa cấu trúc đề: lập danh sách slot có thứ tự
    [(slot_no, section_code, item_type, topic_id, difficulty, points, stem_md, options_md, source_answer, has_figure)]
        |
        v
[4] Xác định ma trận / Blueprint đích: giữ đúng tổng số câu, tỉ lệ Phần I / II / III, phân bố chủ đề & mức độ (NB/TH/VD/VDC) của đề gốc
        |
        v
[5] Sinh câu hỏi tương tự theo từng slot (chỉ sinh ngoài DB transaction; câu có hình vẽ không thể vẽ lại -> giữ nguyên hoặc cảnh báo GV giữ/thay tay)
        |
        v
[6] Kiểm chứng đáp án độc lập:
    - Với SHORT_NUMERIC: bắt buộc qua SymPy checker (`verify_numeric_answer`)
    - Chạy solve độc lập vòng kiểm tra không thấy đáp án vừa sinh; lệch đáp án -> gắn cờ `DISPUTED` để GV chú ý
        |
        v
[7] Kiểm tra trùng lặp (`dedup`): so `content_hash` & `structural_hash` với câu gốc và các câu cùng đợt để tránh AI chép lại đề cũ
        |
        v
[8] Giáo viên duyệt từng câu trên UI (sửa câu chữ/đáp án hoặc giữ câu gốc ở những slot bị cờ `DISPUTED` / `HAS_FIGURE`)
        |
        v
[9] Lưu các câu đã duyệt (`questions` PUBLISHED thuộc tenant của GV) -> tạo `assessment` + `assessment_version` mới (giữ nguyên thang điểm) -> tùy chọn giao lớp
```

* **Hợp đồng Backend mới (module `assembly` + `generation`):**
  * `POST /api/v1/teacher/assessments/similar/draft` (`multipart/form-data`: file PDF/DOCX, `subject_code`, `grade_band`, `variation_count=1`): thực thi bước [2]–[7] ngoài DB transaction, trả về `SimilarPaperDraftResponse` (danh sách các slot kèm câu gốc, câu tương tự đề xuất, `verification_flag`, `dispute_reason`).
  * `POST /api/v1/teacher/assessments/similar/commit` (`JSON`: danh sách câu GV đã duyệt/chỉnh + `title`, `duration_minutes`, optional `class_id`): thực thi bước [8]–[9] trong transaction ngắn, tạo đề thi hoàn chỉnh và trả về `TeacherPaperResponse`.

---

## 5. Lộ trình 5 Giai đoạn Chi tiết & Cổng Kiểm tra

### Pha 0 — Khóa V1 & Xác lập Baseline *(Làm ngay)*
* **Việc cần làm:**
  1. Kiểm tra chạy local/staging với `LEGACY_HTML_ENABLED=false` cho cả FastAPI và Worker.
  2. Kiểm kê endpoint Frontend, `app/cli.py`, `app/worker.py`, `app/ops/seed_demo.py`, `app/ops/seed_pilot.py`.
  3. Di chuyển `hash_password`, `verify_password`, `normalize_email`, `password_problem` sang `app/platform/passwords.py`.
  4. Chạy bộ baseline test (`ruff`, `lint-imports`, `alembic check`, `pytest`, `tsc`, `vitest`) và lưu kết quả.
* **Tiêu chí qua cổng 0:** `seed_demo.py` & `seed_pilot.py` không còn import `app.security`; bảng kiểm kê endpoint & CLI hoàn tất; baseline test xanh.

### Pha 1 — Port & Nâng cấp toàn bộ Tính năng V1 giữ lại (Toán 12 làm chuẩn kiểm chứng)
* **Các hạng mục thực hiện (đều chạy async/ngoài DB transaction, tôn trọng `.importlinter`):**
  1. **1.1 PDF sạch, Rebrand & Preview 2 trang** (mục 4.2): Playwright + `PDFEngineAdapter` + xóa watermark/tên GV cũ (`rebrand_pdf_preserve_exam_title`).
  2. **1.2 Học sinh tự đăng ký & Tham gia lớp qua link** (`access` + `classes` + Next.js `/lop-hoc/tham-gia/[invite_code]`, mục 2).
  3. **1.3 Workflow sinh đề tương tự `SIMILAR`** (9 bước giữ cấu trúc đề gốc, mục 4.3).
  4. **1.4 Chấm tự luận AI (`ESSAY`):** Nối worker outbox trên sự kiện `attempt.submitted` (module `grading` + `ai_solver`) chấm các câu `ESSAY` chưa có điểm rubric, làm tròn theo thang 0.25, lưu revision điểm kèm feedback & lời giải chuẩn; giáo viên vẫn có quyền `override_grade`.
  5. **1.5 Job 1 (Font/Taxonomy Healer) & Double-Blind Job 2:** Nâng cấp `background_audit_jobs.py` vào `quality` + `ai_solver` + `review` — bước 1 chạy regex sửa lỗi TCVN3/LaTeX miễn phí; bước 2 giải độc lập vòng 2 với độ ưu tiên ngoài transaction DB: đồng thuận → `VERIFIED`, sai khác → `DISPUTED` vào hàng đợi `review`.
  6. **1.6 Tự tách Lý thuyết 4 block kiểu VietJack (`study_guide_parser`):** Nâng cấp `split_study_guide_and_questions` sang `parsers` + `content` + `drive_sync/auto_ingest.py` để bóc tự động 4 loại block (`THEORY_SUMMARY`, `FORMULA_BOX`, `METHOD_GUIDE`, `NOTES_TIPS`) thay vì 1 block thô.
  7. **1.7 Nút Học sinh tự tạo bài luyện sau khi nộp & từ học liệu:** Nối UI Next.js vào `POST /api/v1/practice-sessions` & `recommendations` để luyện ngay phần yếu (< 50%).
  8. **1.8 Import hàng loạt từ file mẫu Excel `.xlsx` / `.docx` / `.txt` (`question_import.py`):** Port pure parser + generator template từ `app/question_import.py` & `app/import_templates.py` sang `parsers` + `questions` (`GET /api/v1/questions/bulk-import/template.{xlsx,docx,txt}`, `POST .../preview`, `POST .../confirm`, chỉ `CONTENT_AUTHOR` / `ADMIN`, không tốn AI token, hỗ trợ dedup & tùy chọn tạo luôn `assessment`).
* **Các phần V1 chủ động BỎ (không port, xóa luôn ở Pha 3):**
  * Xuất `.xlsx` V1 (giữ xuất CSV của `gradebook`).
  * Admin UI gia hạn Pro thủ công & Form `/plans/request` (sử dụng module `billing` khi mở thu phí).
  * Cổng tìm kiếm `/academic` & đóng gói PDF sách/tuyển tập (`books.py`, `anthologies`).
* **Song song với Pha 1:** Hoàn tất bỏ quyền ghi `TEACHER` ở `taxonomy`/`content`/`knowledge_graph` và tách `AiSolver` ra khỏi `tenant_transaction(...)` ở `from_pdf`, `fetch_import`, `auto_ingest`.

### Pha 2 — Kiểm thử End-to-End *(Cổng bắt buộc trước khi xóa V1)*
Chạy kiểm thử đầy đủ bằng tay + tự động trên môi trường sạch (`LEGACY_HTML_ENABLED=false`, có `GEMINI_API_KEY` thật):
1. `CONTENT_AUTHOR` nạp/duyệt câu hỏi vào ngân hàng Toán 12.
2. `TEACHER` upload đề Toán 12 gốc (bằng `from-pdf` hoặc tạo từ Ma trận chủ đề).
3. `TEACHER` chạy workflow `SIMILAR`, rà cờ kiểm chứng và duyệt tạo đề tương tự.
4. `TEACHER` tải PDF sạch của đề thi (không lộ đáp án) và xem trước/in được.
5. `TEACHER` tạo lớp / lấy link `/lop-hoc/tham-gia/[invite_code]` và giao bài thi.
6. `LEARNER` mới mở link, tự đăng ký (`POST /api/v1/auth/register`) và vào đúng lớp (`POST /api/v1/classes/join-by-code`).
7. `LEARNER` làm bài trên cả Desktop & Mobile: kiểm tra autosave 2 tầng (IndexedDB + server), ngắt mạng/reload vẫn khôi phục bài làm, nộp bài idempotent.
8. Hệ thống chấm điểm chính xác cả 3 dạng THPTQG 2025 (`SINGLE_CHOICE`, `CLUSTER_TRUE_FALSE`, `SHORT_NUMERIC`), hiển thị báo cáo điểm/chủ đề yếu cho HS và phổ điểm/xuất CSV cho GV.

### Pha 3 — Phân loại Test & Loại bỏ Code V1 *(Chỉ làm sau khi Pha 2 đạt 100%)*
* **Bước 3.1 — Phân loại toàn bộ ~43 file test V1 thành 4 nhóm (không xóa hàng loạt):**
  * **Nhóm A (Nghiệp vụ còn giá trị):** Ví dụ `test_similar.py`, `test_library_publish.py`, `test_pdf_rebrand.py`, `test_pdf_redaction.py`, `test_freemium_pro.py` → viết test tương ứng cho module V11.3 trước khi gỡ bản V1.
  * **Nhóm B (Kiểm thử tương thích migration / backfill):** Ví dụ `test_worker_v113.py`, test backfill → giữ lại cho đến hết Pha 4.
  * **Nhóm C (Logic dùng chung):** Ví dụ `test_plain_math.py`, `test_subjects_difficulty.py`, `test_exam_import_keys.py`, `test_unpack_archive.py`, `test_sections_ui.py` → chuyển import sang `app/domain/`, `app/contracts/`, `app/platform/`, `app/modules/parsers/`.
  * **Nhóm D (Chỉ test UI HTML Jinja / router V1 cũ):** Ví dụ `test_maker.py`, `test_plans.py`, `test_admin_data.py`, `test_legacy_html_flag.py` → chỉ loại bỏ sau khi Pha 2 đã nghiệm thu giao diện Next.js thay thế.
* **Bước 3.2 — Gỡ code V1 theo đợt (mỗi đợt chạy lại `ruff`, `lint-imports`, toàn bộ `pytest` & `vitest`):**
  1. Gỡ router HTML & templates V1: `app/routers/`, `app/templates/` (trừ phần template PDF nếu dùng chung), `app/static/js/attempt.js`, `app/deps.py`, `app/templating.py`, `app/attempts.py`, `app/scope.py`, `app/plans.py`, `app/services/academic_api.py`.
  2. Gỡ pipeline & AI V1 (sau khi đã tách hết phần tái sử dụng): `app/application/`, `app/ai/`, `app/pipeline/`, `app/question_import.py`, `app/question_rules.py`, `app/import_templates.py`, `app/curriculum_data.py`, `app/grades_data.py`, `app/sections_data.py`, `app/demo_data.py`, các legacy loop trong `app/worker.py`, và lệnh legacy trong `app/cli.py`.
  3. Gỡ nhánh `if settings.legacy_html_enabled:` trong `app/main.py` & `app/config.py`.

### Pha 4 — Dọn Database & Đóng gói Pilot Release
Hiện `app/models.py` đang khai báo **23 bảng legacy** (`legacy_users`, `categories`, `legacy_questions`, `question_categories`, `exams`, `exam_questions`, `exam_enrollments`, `exam_attempts`, `import_jobs`, `crawler_sites`, `crawl_runs`, `crawled_questions`, `crawl_category_map`, `ai_usage`, `library_documents`, `library_views`, `answer_keys`, `ai_cache`, `knowledge_units`, `knowledge_articles`, `exam_targets`, `target_curriculum_mappings`, `question_target_tags`).

* **Checklist bắt buộc trước khi viết migration `DROP TABLE` bất kỳ bảng legacy nào:**
  1. Kiểm tra không còn khóa ngoại (`pg_constraint`) từ bảng V11.3 nào trỏ tới bảng legacy.
  2. Kiểm tra không còn view, trigger, function (`pg_proc`, `pg_trigger`, `pg_views`) hay worker job nào tham chiếu tới bảng legacy.
  3. Đã chạy backfill (`app/ops/run_backfill.py`) nếu DB đang có dữ liệu thật và đối soát đủ số bản ghi + checksum.
  4. Có file backup (`pg_dump`) trước migration và đã test script/quy trình rollback (`alembic downgrade` + restore).
  5. Kiểm tra runtime (`pg_stat_user_tables`, app logs) xác nhận không còn ứng dụng, script cron hay CLI nào query vào các bảng đó.
  6. Kiểm tra lại phân quyền (`ulp_api`, `ulp_app_rw`, v.v.) và dữ liệu sau migration trên bản sao staging trước khi chạy production.
* **Đóng gói Pilot Release:**
  * Kiểm thử `pg_dump` / `pg_restore` thực tế.
  * Build lại Docker từ `docker-compose.pilot.yml`.
  * Chạy smoke test trên môi trường sạch (tạo tenant, seed, chạy đủ luồng GV & HS) -> bàn giao cho 5–10 giảng viên thí điểm.

---

## 6. Bảng Tiêu chí Nghiệm thu Chính thức (Teacher Testing Release Gate)

| # | Tiêu chí | Điều kiện đạt (Definition of Done) |
|---|---|---|
| 1 | Một Frontend | Duy nhất Next.js (`:3000`); không còn route HTML Jinja nào được mount |
| 2 | Một Backend | Duy nhất V11.3 (`/api/v1/*`); `LEGACY_HTML_ENABLED` đã gỡ hoặc tắt hoàn toàn |
| 3 | Một luồng đăng nhập | Chỉ đăng nhập 1 lần qua `POST /api/v1/auth/login` (JWT), không tồn tại cookie `exam_session` legacy |
| 4 | Một nguồn dữ liệu | Không dual-write giữa bảng legacy và bảng V11.3 |
| 5 | Tạo đề | GV tạo được đề Toán 12 theo chủ đề/ma trận và từ file PDF (AI tự giải); không chạm kho ngân hàng chung |
| 6 | Sinh đề tương tự | Workflow `SIMILAR` giữ cấu trúc đề gốc, qua bước kiểm chứng & cho GV duyệt trước khi tạo đề mới |
| 7 | Xuất đề PDF | Tải được bản PDF sạch (đạt chất lượng in phát lớp) và bản preview 2 trang cho tài khoản Free |
| 8 | Tham gia thi | Học sinh tự mở link `/lop-hoc/tham-gia/[invite_code]`, tự đăng ký/đăng nhập và vào đúng lớp |
| 9 | Làm bài | Autosave IndexedDB + server hoạt động ổn trên Desktop & Mobile, khôi phục được khi mất mạng/F5 |
| 10 | Chấm điểm | Chấm chính xác 3 dạng THPTQG 2025 (`SINGLE_CHOICE`, `CLUSTER_TRUE_FALSE`, `SHORT_NUMERIC`) theo thang điểm cấu hình |
| 11 | Phân quyền & RLS | Học sinh lớp này không đọc được bài/điểm của lớp khác; GV không đọc/sửa được kho ngân hàng câu hỏi chung |
| 12 | Vận hành | Có log có `correlation_id`, backup/restore DB đã test thành công và tài liệu runbook khôi phục cho Pilot |

---

## 7. Backlog Nâng cấp Kiến trúc Mục lục & Tự động Phân loại (Làm Sau Pilot / Trước Pha 4 Backfill)

Thiết kế mục lục ngân hàng câu hỏi V11.3 giữ kiến trúc **3 trục độc lập** trên `questions` (`app/modules/questions/internal/models.py`), tránh lặp lại tình trạng trộn lẫn *Bài học / Kỳ thi / Mức độ* trên cùng một cây như `categories` của V1:
1. **Trục Chuyên đề / Dạng bài:** `primary_taxonomy_node_id` (`taxonomy_nodes` dùng PostgreSQL `ltree` `code_path`) & `curriculum_node_id` (`curriculum_nodes` 4 cấp SGK).
2. **Trục Kỳ thi / Mục tiêu:** `exam_framework_tags` (`ARRAY(VARCHAR(50))`, index GIN) — đa nhãn đồng thời (`["SGK_KNTT", "THPTQG", "DGTD_TSA", "DGNL_HSA", "HSG"]`).
3. **Trục Độ khó nhận thức:** `difficulty_level` (`NB`, `TH`, `VD`, `VDC`; câu HSG dùng `VDC` + tag `"HSG"`).

Các đầu việc nâng cấp ghi nhận cho giai đoạn tiếp theo:

| # | Hạng mục | Phạm vi file liên quan | Thời điểm ưu tiên | Ghi chú kỹ thuật |
|---|---|---|---|---|
| 1 | **Gắn `primary_taxonomy_node_id` & `curriculum_node_id` khi backfill dữ liệu V1** | `app/ops/run_backfill.py` | **Trước khi `DROP TABLE` ở Pha 4** *(nếu DB có dữ liệu V1)* | Hiện stage `questions` mới backfill `target_tags` → `exam_framework_tags`, chưa truyền `primary_taxonomy_node_id` / `curriculum_node_id` và chưa đọc `question_categories` / `question_target_tags`. |
| 2 | **Phân loại AI 2 tầng / lọc theo `root_path` Môn-Lớp** | `app/infrastructure/ai_solver.py`, `app/modules/questions/internal/machine_ingest.py` | Sau Pilot (khi mở đa môn) | Hiện `build_prompt()` cắt `req.taxonomy_nodes[:200]`. Khi tổng Dạng bài > 200 across 10–11–12, cần lọc trước theo `root_path` Môn/Khối hoặc phân loại 2 bước (*Chọn Chương → Chọn Bài/Dạng con*). |
| 3 | **Tự động đồng bộ `curriculum_node_id` ↔ `primary_taxonomy_node_id`** | `app/modules/taxonomy/`, `app/modules/curriculum/`, `app/modules/questions/` | Sau Pilot | Tự tra `taxonomy_mappings` để điền nốt cây còn lại ở Backend; UI GV/HS chỉ cần thao tác với 1 cây mục lục 4 cấp thống nhất. |
| 4 | **Tự động gắn mục lục cho Tài liệu (`content_items`)** | `app/modules/drive_sync/internal/auto_ingest.py`, `app/modules/content/` | Sau Pilot | Chạy `keyword_topic` (từ tên file + heading + tóm tắt) khi nhập học liệu Drive để gán `primary_taxonomy_node_id` thay vì để `NULL`. |
| 5 | **Liên kết đa chuyên đề phụ (`question_secondary_taxonomy_nodes`)** | Migration mới + `app/modules/questions/`, `app/modules/assembly/` | Khi cần 1 câu thuộc nhiều nhánh cây | Chỉ thêm bảng N–N mỏng nếu nhu cầu tra cứu liên chuyên đề tăng cao; C04 Matrix Builder vẫn neo theo `primary_taxonomy_node_id` và `DISTINCT` để không bốc trùng câu trong 1 đề. |

