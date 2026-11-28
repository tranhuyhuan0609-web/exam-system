-- DEV ONLY (DB local): hoàn tác việc promote câu hỏi Drive (GDRIVE-) sang tenant system-public.
-- Bản sao do `python -m app.cli promote-public --clear-for-public GDRIVE-` tạo ra có mã `SYS-GDRIVE-...`.
-- Script chỉ chuyển chúng sang ARCHIVED (giống `archive_promoted_question`), không xóa dữ liệu.
--
--   docker exec -i exam-gemini-db-1 psql -U exam -d exam < scripts/dev_undo_gdrive_promotion.sql
BEGIN;
UPDATE questions
   SET publication_status = 'ARCHIVED'
 WHERE tenant_id = '00000000-0000-0000-0000-000000000000'
   AND stable_code LIKE 'SYS-GDRIVE-%'
   AND publication_status = 'PUBLISHED';
COMMIT;
