# Bàn giao Backend Pha 0 + Pha 1 cho Frontend (`V1_TO_V11_3_CONSOLIDATION_PLAN.md`)

**Ngày:** 2026-11-17 (cập nhật Pha 2: mục 6–7) · **Nhánh:** `chore/lazy-legacy-routers` · **Alembic head:** `a8b9c0d1e2f3`
**Schema đầy đủ (OpenAPI 3.1, sinh từ `app.openapi()`):** [`openapi_pha1_v1_port.json`](openapi_pha1_v1_port.json)

Mọi route đều là `/api/v1/*`, nhận `Authorization: Bearer <JWT>` (trừ chỗ ghi “không cần token”). Lỗi luôn là
`application/problem+json` có `reason` (mã máy đọc) — UI nên hiển thị theo `reason`, không theo `detail`.

---

## 1. Học sinh tự đăng ký & vào lớp bằng link (Pha 1.2) — trang `/lop-hoc/tham-gia/[invite_code]`

### `GET /api/v1/classes/invite/{invite_code}` — không cần token
200:
```json
{ "invite_code": "12A1-2026", "class_name": "Lớp 12A1", "academic_year": "2025-2026",
  "school_name": "H2Edu Demo", "tenant_slug": "h2edu-demo" }
```
404 `reason=INVITE_NOT_FOUND` (mã sai / lớp đã đóng) · 429 (`Retry-After`) khi đoán sai mã quá nhiều lần.
Không bao giờ trả danh sách học sinh hay tên giáo viên.

### `POST /api/v1/auth/register` — không cần token
Body:
```json
{ "email": "hs@example.com", "password": "≥ 8 ký tự", "display_name": "Nguyễn Văn A",
  "birth_year": 2008, "invite_code": "12A1-2026", "tenant_slug": null }
```
`invite_code` là cách bình thường; `tenant_slug` chỉ dùng được khi trường bật `open_registration`.
201:
```json
{ "access_token": "<JWT>|null", "token_type": "bearer", "expires_in": 3600|null,
  "account_status": "ACTIVE|PENDING_PARENTAL_CONSENT", "tenant_id": "…", "tenant_slug": "h2edu-demo",
  "membership_id": "…", "user_id": "…", "roles": ["LEARNER"], "entitlement_tier": "FREE",
  "invite_class_id": "…|null" }
```
- `access_token = null` khi học sinh < 16 tuổi (`PENDING_PARENTAL_CONSENT`): hiển thị “chờ phụ huynh xác nhận”.
- Lỗi: 409 `EMAIL_TAKEN` (→ chuyển sang tab Đăng nhập), 422 `WEAK_PASSWORD` / `INVALID_EMAIL` /
  `INVALID_BIRTH_YEAR` / `TENANT_REQUIRED`, 404 `INVITE_NOT_FOUND`, 403 `REGISTRATION_CLOSED`, 429.

### `POST /api/v1/classes/join-by-code` — token LEARNER
Body `{ "invite_code": "12A1-2026" }` → 200:
```json
{ "class_id": "…", "class_name": "Lớp 12A1", "academic_year": "2025-2026", "already_member": false,
  "member": { "id": "…", "tenant_id": "…", "class_id": "…", "membership_id": "…", "role_in_class": "STUDENT",
              "status": "ACTIVE", "joined_at": "…", "left_at": null } }
```
403 (không phải LEARNER) · 404 `INVITE_NOT_FOUND` · 409 `INVITE_OTHER_TENANT` kèm `tenant_slug`
(→ yêu cầu đăng nhập lại với `tenant_slug` đó).

**Luồng UI:** GET invite → (Đăng ký: `register` với `invite_code` | Đăng nhập: `/auth/login` với `tenant_slug` của
invite) → `join-by-code` với token vừa nhận → vào `/` hoặc `/phong-thi`.

---

## 2. Tải đề PDF (Pha 1.1) — nút “Tải đề PDF sạch (In lớp)” trên `/teacher/exam-builder`

### `GET /api/v1/assessments/{assessment_id}/pdf?include_solutions=false`
- Trả `application/pdf` (`Content-Disposition: attachment; filename="…pdf"`), bản `include_solutions=true` thêm bảng
  đáp án + lời giải.
- Ai được tải: giáo viên đã xuất bản hoặc đã giao đề đó, hoặc admin của trường. LEARNER/CONTENT_AUTHOR → 403;
  đề không thuộc quyền → 404; 503 `PDF_RENDERER_UNAVAILABLE` khi máy chủ không có Chromium.
- Gọi bằng `fetch` (có Bearer) rồi `URL.createObjectURL(blob)`; không dùng `<a href>` trần vì cần header.

### `GET /api/v1/content/{content_item_id}/preview.pdf` — nút “Xem thử 2 trang” trên `/hoc-lieu/[slug]`
- Tối đa 2 trang đầu, có dải “BẢN XEM THỬ”; header `X-Total-Pages`, `X-Access-Tier`. 404 khi tài liệu chưa xuất bản
  hoặc không có PDF. Bản đầy đủ vẫn chỉ qua signed URL của asset (theo gói).

---

## 3. Sinh đề tương tự `SIMILAR` (Pha 1.3) — Tab 3 trên `/teacher/exam-builder`

### `POST /api/v1/teacher/assessments/similar/draft` (`multipart/form-data`)
Trường: `file` (.pdf/.docx), `subject_code` (vd `math`), `grade_band` (mặc định `GRADE_12`), `variation_count` (1–3).
Chạy lâu (AI) — hiện spinner, timeout phía client ≥ 3 phút. Không lưu gì ngoài hình của câu có hình vẽ.
200 `SimilarPaperDraftResponse`:
```json
{ "source_filename": "de-goc.pdf", "subject_code": "math", "grade_band": "GRADE_12", "variation_count": 1,
  "slot_count": 40, "total_points": "10.00",
  "sections": [{ "section_code": "PART_I", "item_type": "SINGLE_CHOICE", "question_count": 12, "points": "3.00" }],
  "slots": [{
    "slot_no": 1, "section_code": "PART_I", "item_type": "SINGLE_CHOICE", "points": "0.25",
    "has_figure": false, "figure_asset_ids": [], "slot_flag": null, "original_label": "Câu 1",
    "original":   { "item_type", "stem_text", "options": [{"key":"A","text":"…"}], "answer_schema", "solution_steps",
                    "difficulty_level", "taxonomy_node_id", "content_hash", "structural_hash" },
    "candidates": [{ "variant_no": 1, "question": { …như original… },
                     "verification_flag": "VERIFIED|DISPUTED|UNVERIFIED|INVALID",
                     "dispute_reasons": ["INDEPENDENT_SOLVE_DISAGREES", "SYMPY_MISMATCH", "COPIES_THE_ORIGINAL", …],
                     "checker_answer": {"correct_option": "B"}, "numeric_check": "MATCH|MISMATCH|UNVERIFIED:…|null" }]
  }],
  "warnings": ["NO_SIMILAR_WRITTEN:Câu 7"] }
```
- `slot_flag = "HAS_FIGURE"`: không sinh câu mới, giữ câu gốc (gửi lại `figure_asset_ids` khi commit) — UI báo GV.
- `DISPUTED` / `INVALID`: tô đỏ, bắt GV sửa hoặc chọn “Giữ câu gốc”. `UNVERIFIED`: tô vàng (chưa kiểm được).
- 422 `reason`: `INVALID_FILE`, `NO_QUESTIONS_FOUND`, `FILE_TOO_LARGE`, `INVALID_VARIATION_COUNT`.

### `POST /api/v1/teacher/assessments/similar/commit` (JSON)
```json
{ "title": "Đề tương tự số 1", "subject_code": "math", "grade_band": "GRADE_12", "duration_minutes": 90,
  "class_id": "…|null", "starts_at": null, "due_at": null,
  "questions": [{ "slot_no": 1, "item_type": "SINGLE_CHOICE", "stem_text": "…",
                  "options": [{"key":"A","text":"…"}, …], "answer_schema": {"correct_option":"A"},
                  "points": "0.25", "difficulty_level": "TH", "taxonomy_node_id": "…|null",
                  "solution_steps": "…|null", "figure_asset_ids": [] }] }
```
Mỗi slot gửi đúng 1 câu (câu đề xuất đã sửa, hoặc câu gốc). `duration_minutes` ∈ {15,30,45,60,90,120,150,180}.
201 (giống `from-pdf`): `{ assessment_id, assessment_version_id, assignment_id, title, question_count,
skipped_question_count, duration_minutes, exam_room_url, assignment_url }`.
422 `reason`: `INVALID_QUESTION` (kèm số slot trong `detail`), `INVALID_DURATION`, `DUPLICATE_SLOT`, `EMPTY_PAPER`, ….

---

## 4. Nhập hàng loạt từ file mẫu (Pha 1.7) — Tab Excel/Text trên `/studio/imports` (CONTENT_AUTHOR / ADMIN)

- `GET /api/v1/questions/bulk-import/template.xlsx|.docx|.txt` → file mẫu (tải bằng `fetch` + Bearer).
- `POST /api/v1/questions/bulk-import/preview` (`multipart`: `file`, `default_difficulty` = NB|TH|VD|VDC) → 200:
  ```json
  { "filename": "…", "total_count": 4, "importable_count": 2, "error_count": 1, "duplicate_count": 1,
    "questions": [{ "index": 0, "label": "Câu 1", "item_type": "SINGLE_CHOICE", "stem_text": "…",
                    "options": [{"key":"A","text":"…"}], "answer_schema": {"correct_option":"C"}|null,
                    "difficulty_level": "TH", "explanation": "…", "content_hash": "…",
                    "errors": ["…"], "warnings": ["…"], "duplicate_question_id": "…|null",
                    "duplicate_of_index": 0|null, "importable": true }] }
  ```
  Không lưu gì. 422 `INVALID_IMPORT_FILE` (sai định dạng, > 5 MB, > 500 câu, không có “Câu 1:”).
- `POST /api/v1/questions/bulk-import/confirm` (JSON):
  ```json
  { "questions": [ {label, item_type, stem_text, options, answer_schema, difficulty_level, explanation} ],
    "rights_status": "PENDING_REVIEW|OWNED|LICENSED|ALLOWED_DERIVATIVE", "taxonomy_node_id": "…|null",
    "exam_framework_tags": ["SGK_KNTT"], "submit_for_review": false }
  ```
  → `{ created_count, duplicate_count, rejected_count, question_ids, duplicate_question_ids,
  rejected: [{label, reason}], review_task_ids }`. Gửi lại đúng các mục `importable` của preview (có thể đã sửa);
  server kiểm tra lại toàn bộ. TEACHER → 403.

---

## 5. Thay đổi phía sau không cần UI mới (để UI hiển thị đúng)

- **Chấm tự luận AI (1.4):** câu `ESSAY` trong phòng thi lưu `response_payload = {"essay_text": "…"}` (vẫn đọc
  `text_value`). Sau khi nộp, điểm lần 1 để câu tự luận `status = REQUIRES_RUBRIC_GRADING`; worker chấm và ghi
  revision mới `grade_reason = RUBRIC_AI`, mỗi câu tự luận có `status = RUBRIC_AI`, `earned_points` (bước 0,25),
  `rubric_feedback`, `reference_solution`, `graded_by_ai: true`; AI thất bại 3 lần → `REQUIRES_MANUAL_GRADING`. GV vẫn
  `override` như cũ.
- **Job 1 / Job 2 (1.5):** câu mới nhập được sửa font TCVN3/LaTeX miễn phí; giải mù lần 2 → `AUTO_VERIFIED` hoặc
  `DISPUTED` + review task hàng đợi `DISPUTED_ANSWER` (severity HIGH) — hàng đợi review có thể lọc theo tên này.
- **Học liệu Drive (1.6):** file chuyên đề không phải đề thi thành nhiều block `THEORY_SUMMARY`, `FORMULA_BOX`,
  `METHOD_STEPS`, `TIP_WARNING` (payload `{heading?, text, source}`), thay vì 1 block thô.
- **Nút “Luyện phần yếu” (mục 1.7 của plan):** dùng `POST /api/v1/practice-sessions` có sẵn, backend không đổi.

---

## 6. Trang kết quả `/ket-qua/[attempt_id]` — `GET /api/v1/attempts/{attempt_id}/grade`

Token của học sinh làm bài, giáo viên của lớp được giao (hoặc người giao bài), hoặc admin của trường.
200 `AttemptGradeResponse` — **mọi điểm là số JSON** (không phải chuỗi):
```json
{ "attempt_id": "…", "grade_id": "…", "revision_no": 2, "grade_reason": "RUBRIC_AI",
  "total_score": 4.25, "max_score": 5.0,
  "section_breakdown": { "PART_I_MCQ": { "score": 1.0, "max_points": 1.0, "item_count": 1,
                                        "earned": "1.00", "max": "1.00", "items": "1" } },
  "items": [ { "question_version_id": "…", "section_code": "PART_IV_ESSAY", "item_type": "ESSAY",
               "status": "RUBRIC_AI", "is_correct": false, "points": 2.25, "earned_points": 2.25, "max_points": 3.0,
               "rubric_feedback": "…", "reference_solution": "…", "graded_by_ai": true, "difficulty_level": "VD" } ],
  "graded_at": "…", "released_at": "…|null",
  "visible_because": "RELEASED|REVEAL_POLICY|SELF_PRACTICE|STAFF", "pending_essay_count": 0 }
```
- `items` theo đúng thứ tự câu của đề; `status` ∈ `GRADED` (câu chấm tự động; đúng/sai xem `is_correct`),
  `REQUIRES_RUBRIC_GRADING` (đang chờ AI), `REQUIRES_MANUAL_GRADING` (AI bỏ cuộc, chờ GV), `RUBRIC_AI` (AI đã chấm).
- **Khi nào học sinh thấy điểm:** GV đã công bố (`POST /grades/{grade_id}/release` → `released_at`), hoặc
  `reveal_policy` của bài giao cho phép (`IMMEDIATE`; `AFTER_DUE` sau hạn; `MANUAL_RELEASE` sau khi bật), hoặc bài
  tự luyện không thuộc bài giao nào. Ngược lại: **409 `reason=GRADE_NOT_RELEASED`** → UI hiển thị “chờ công bố điểm”.
- 404: chưa có điểm (vừa nộp, worker chưa chấm) hoặc bài không thuộc quyền xem → UI hiển thị “đang chấm”.
- Bài giao tạo từ `from-pdf` / `similar/commit` mặc định `reveal_policy = AFTER_DUE`: không có hạn nộp thì học sinh
  chỉ thấy điểm khi GV công bố (nút “Công bố điểm” gọi `/grades/{id}/release`, hoặc
  `PATCH /api/v1/assignments/{id}` `{"reveal_policy": "IMMEDIATE"}`).

## 7. Danh sách nguồn crawler `/admin/sources` — `GET /api/v1/crawler/sources`

Query: `policy_status` (tuỳ chọn, vd `ACTIVE`, `PAUSED_MANUAL`), `limit` (1–500, mặc định 200). Vai trò như các route
crawler khác (ADMIN, TENANT_ADMIN, CONTENT_AUTHOR, REVIEWER…; TEACHER → 403). Chỉ trả nguồn của tenant trong JWT.
200 `CrawlerSourceListResponse`:
```json
{ "total": 1,
  "items": [ { "id": "…", "tenant_id": "…", "name": "VietJack Vật lí 11", "base_uri": "https://vietjack.com",
               "adapter_key": "web_html_v1", "rights_status": "LICENSED", "policy_status": "PAUSED_MANUAL",
               "allowed_domains": ["vietjack.com"], "allowed_path_prefixes": ["/"], "min_interval_sec": 5.0,
               "created_at": "…", "url_count": 0, "last_fetched_at": null } ] }
```
Mỗi phần tử giữ đúng schema `CrawlerSourceResponse` của `POST /crawler/sources` + `url_count`, `last_fetched_at`.

## 8. Dữ liệu seed cho Pha 2 (`python -m app.ops.seed_demo`)

- Lớp `class-12a1` (invite code `class-12a1`) → thử `/lop-hoc/tham-gia/class-12a1`.
- Học liệu `de-cuong-on-tap-toan-12` (`STUDENT_PRO`, PDF 4 trang) → `GET /content/{id}/preview.pdf` trả 2 trang.
- Đề “Kiểm tra 15 phút Toán 12 có tự luận (demo)” (trắc nghiệm, trả lời ngắn, ESSAY), giao cho `class-12a1` với
  `reveal_policy = IMMEDIATE` → luồng nộp bài → AI chấm tự luận (cần `GEMINI_API_KEY` ở worker) → trang kết quả.

## 9. Cào theo site (VietJack, loigiaihay, hoc247, tuyensinh247) — `/admin/sources` (cập nhật Pha 3)

- `GET /api/v1/crawler/sources/site-adapters` → `[{ adapter_key, name, base_url, parser, seed_count, refresh_days,
  allowed_domain }]`: các giá trị dùng cho trường `adapter_key` khi tạo nguồn (`POST /crawler/sources`, kèm
  `allowed_domains: [allowed_domain]`, `base_uri: base_url`).
- `POST /api/v1/crawler/sources/{id}/site-crawl` body `{ "seed_urls": null | ["…"] }` → `{ source_id, queued_count,
  queued }`: đưa seed của site (mặc định toàn bộ seed trong cấu hình) vào hàng đợi; worker tự đi mục lục và nhập câu hỏi
  (DRAFT). Người gọi là tác giả của câu được nhập. 422 `policy_code=NO_SITE_ADAPTER`, 403 (URL ngoài allowlist /
  robots / SSRF).
- `POST /api/v1/crawler/sources/{id}/discover` body `{ "url": "…" }` → `{ source_id, url, http_status, found,
  queued_count, queued, already_known, drift_detected }`: đọc ngay một trang mục lục (nút “Quét trang này”).
- Tiến độ: `GET /api/v1/crawler/sources` (`url_count`, `last_fetched_at`) — mỗi lượt worker xử lý vài trang/tenant,
  mỗi domain giữ nhịp cào riêng; câu có ảnh trên trang nguồn chưa được nhập.

## 10. Thay đổi hành vi (Pha 3)

- Đề tạo từ `from-pdf` / `similar/commit` có lớp: **không đặt `due_at` → `reveal_policy = IMMEDIATE`** (học sinh xem
  điểm ngay); có `due_at` → `AFTER_DUE`. Nút “Công bố điểm” vẫn dùng `POST /grades/{grade_id}/release` hoặc
  `PATCH /assignments/{id}` `{"reveal_policy": "MANUAL_RELEASE" | "IMMEDIATE", "manually_released": true}`.
- Backend không còn trang HTML / cookie `exam_session`: mọi lỗi (kể cả 404 ngoài `/api`) là JSON.
- `seed_pilot`: lớp tìm theo tên; lớp mới có mã mời ngẫu nhiên `PILOT-XXXXXXXXXX` (lớp cũ giữ mã cũ).
