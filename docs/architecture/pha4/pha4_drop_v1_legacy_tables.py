# ruff: noqa: E501  (RECREATE_DDL is generated DDL from app/legacy_schema.py, kept verbatim)
"""Pha 4: DROP the 23 V1 legacy tables (DRAFT, NOT in the Alembic chain).

>>> Activation is a reviewed decision, not a refactor: follow docs/architecture/pha4/PHA4_RUNBOOK.md (6 checks on the
>>> real database, a pg_dump, staging), then move this file to alembic/versions/ and set `down_revision` to the head.

Fail-closed:
* nothing outside the 23 tables may depend on them: one `DROP TABLE ... RESTRICT` statement, never CASCADE, so a
  foreign key, view or rule found in production that the dev database did not have stops the migration;
* a legacy table that still holds rows is dropped only with `ULP_PHA4_PG_DUMP_SHA256` set to the SHA-256 of the
  pg_dump taken of those tables (proof the rows can be restored), otherwise the migration refuses and names them.

Downgrade recreates the 23 tables EMPTY (structure, indexes, CHECK-based enums, sequences and the grants
`ulp_app_rw` had: arwd on tables, SELECT/USAGE on sequences) from the DDL embedded below, generated on 2026-11-26 from
`app/legacy_schema.py`; the rows come back only from the pg_dump (`pg_restore --data-only`).

Revision ID: 6a7b8c9d0e1f
Revises: 5f6a7b8c9d0e  (update to the head at activation time)
Create Date: 2026-11-26
"""

import os
import re

import sqlalchemy as sa

from alembic import op

revision = "6a7b8c9d0e1f"
down_revision = "5f6a7b8c9d0e"
branch_labels = None
depends_on = None

BACKUP_ENV = "ULP_PHA4_PG_DUMP_SHA256"

# dependency order (referenced tables first); dropped in one RESTRICT statement, recreated in this order
LEGACY_TABLES_IN_ORDER = (
    "ai_cache",
    "ai_usage",
    "categories",
    "crawler_sites",
    "exam_targets",
    "legacy_users",
    "crawl_category_map",
    "crawl_runs",
    "exams",
    "import_jobs",
    "knowledge_units",
    "exam_attempts",
    "exam_enrollments",
    "knowledge_articles",
    "legacy_questions",
    "library_documents",
    "target_curriculum_mappings",
    "answer_keys",
    "crawled_questions",
    "exam_questions",
    "library_views",
    "question_categories",
    "question_target_tags",
)

RECREATE_DDL = (
    "CREATE TABLE ai_cache (\n\tkey VARCHAR(64) NOT NULL, \n\tkind VARCHAR(32) NOT NULL, \n\tvalue JSONB NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (key)\n)",
    "CREATE TABLE ai_usage (\n\tday DATE NOT NULL, \n\tprovider VARCHAR(30) NOT NULL, \n\tcalls INTEGER DEFAULT '0' NOT NULL, \n\titems INTEGER DEFAULT '0' NOT NULL, \n\tPRIMARY KEY (day, provider)\n)",
    "CREATE TABLE categories (\n\tid SERIAL NOT NULL, \n\tparent_id INTEGER, \n\tname VARCHAR(300) NOT NULL, \n\tslug VARCHAR(200), \n\tdescription TEXT, \n\tposition INTEGER NOT NULL, \n\tpath VARCHAR(500) NOT NULL, \n\tdepth INTEGER NOT NULL, \n\tdefault_tier VARCHAR(20) DEFAULT 'FREE' NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(parent_id) REFERENCES categories (id) ON DELETE RESTRICT, \n\tUNIQUE (slug), \n\tCONSTRAINT access_tier CHECK (default_tier IN ('FREE', 'PRO'))\n)",
    "CREATE INDEX ix_categories_parent_id ON categories (parent_id)",
    "CREATE INDEX ix_categories_path ON categories (path)",
    "CREATE TABLE crawler_sites (\n\tsite_id VARCHAR(50) NOT NULL, \n\tname VARCHAR(200) NOT NULL, \n\tenabled BOOLEAN DEFAULT 'true' NOT NULL, \n\tconfig JSONB NOT NULL, \n\tlast_run_at TIMESTAMP WITH TIME ZONE, \n\tupdated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (site_id)\n)",
    "CREATE TABLE exam_targets (\n\tid SERIAL NOT NULL, \n\tcode VARCHAR(30) NOT NULL, \n\tgroup_category VARCHAR(30) NOT NULL, \n\tname VARCHAR(255) NOT NULL, \n\taccess_tier VARCHAR(20) DEFAULT 'FREE' NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT target_access_tier CHECK (access_tier IN ('FREE', 'PRO'))\n)",
    "CREATE UNIQUE INDEX ix_exam_targets_code ON exam_targets (code)",
    "CREATE INDEX ix_exam_targets_group_category ON exam_targets (group_category)",
    "CREATE TABLE legacy_users (\n\tid SERIAL NOT NULL, \n\temail VARCHAR(320) NOT NULL, \n\tpassword_hash VARCHAR(255) NOT NULL, \n\tfull_name VARCHAR(200) NOT NULL, \n\trole VARCHAR(20) NOT NULL, \n\tis_active BOOLEAN DEFAULT 'true' NOT NULL, \n\tpro_until TIMESTAMP WITH TIME ZONE, \n\tpro_requested_at TIMESTAMP WITH TIME ZONE, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (email), \n\tCONSTRAINT ck_users_email_lowercase CHECK (email = lower(email)), \n\tCONSTRAINT user_role CHECK (role IN ('ADMIN', 'STUDENT', 'TEACHER'))\n)",
    "CREATE TABLE crawl_category_map (\n\tsite_id VARCHAR(50) NOT NULL, \n\tsource_url VARCHAR(500) NOT NULL, \n\tcategory_id INTEGER NOT NULL, \n\tsource_title VARCHAR(500) NOT NULL, \n\tby_admin BOOLEAN DEFAULT 'false' NOT NULL, \n\tPRIMARY KEY (site_id, source_url), \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE CASCADE, \n\tFOREIGN KEY(site_id) REFERENCES crawler_sites (site_id) ON DELETE CASCADE\n)",
    "CREATE TABLE crawl_runs (\n\tid SERIAL NOT NULL, \n\tsite_id VARCHAR(50) NOT NULL, \n\tstatus VARCHAR(20) NOT NULL, \n\ttrigger VARCHAR(20) NOT NULL, \n\tmax_pages INTEGER, \n\tseed_filter VARCHAR(200), \n\tforce BOOLEAN DEFAULT 'false' NOT NULL, \n\tpages_fetched INTEGER DEFAULT '0' NOT NULL, \n\tpages_skipped INTEGER DEFAULT '0' NOT NULL, \n\tpages_failed INTEGER DEFAULT '0' NOT NULL, \n\tdocs_published INTEGER DEFAULT '0' NOT NULL, \n\terror TEXT, \n\tcreated_by INTEGER, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tstarted_at TIMESTAMP WITH TIME ZONE, \n\tfinished_at TIMESTAMP WITH TIME ZONE, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(site_id) REFERENCES crawler_sites (site_id) ON DELETE CASCADE, \n\tFOREIGN KEY(created_by) REFERENCES legacy_users (id) ON DELETE SET NULL, \n\tCONSTRAINT crawl_run_status CHECK (status IN ('QUEUED', 'RUNNING', 'DONE', 'WARN', 'FAILED'))\n)",
    "CREATE INDEX ix_crawl_runs_site_id ON crawl_runs (site_id)",
    "CREATE TABLE exams (\n\tid SERIAL NOT NULL, \n\troot_id INTEGER NOT NULL, \n\tcategory_id INTEGER NOT NULL, \n\ttitle VARCHAR(300) NOT NULL, \n\tdescription TEXT, \n\texam_mode VARCHAR(20) NOT NULL, \n\tduration_seconds INTEGER NOT NULL, \n\tmax_attempts INTEGER, \n\tavailable_from TIMESTAMP WITH TIME ZONE, \n\tavailable_until TIMESTAMP WITH TIME ZONE, \n\tis_published BOOLEAN DEFAULT 'false' NOT NULL, \n\tquestion_source VARCHAR(20) DEFAULT 'FIXED' NOT NULL, \n\tmatrix JSONB, \n\tshuffle_questions BOOLEAN DEFAULT 'false' NOT NULL, \n\tshuffle_choices BOOLEAN DEFAULT 'false' NOT NULL, \n\tallow_custom_parts BOOLEAN DEFAULT 'true' NOT NULL, \n\tvisibility VARCHAR(20) DEFAULT 'PUBLIC' NOT NULL, \n\tcreated_by INTEGER, \n\torigin_type VARCHAR(20) DEFAULT 'PUBLIC_CRAWLED' NOT NULL, \n\taccess_tier VARCHAR(20) DEFAULT 'FREE' NOT NULL, \n\tpreview_question_count INTEGER DEFAULT '5' NOT NULL, \n\tis_solution_pro_only BOOLEAN DEFAULT 'false' NOT NULL, \n\taccess_token VARCHAR(32), \n\taccess_code VARCHAR(12), \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(created_by) REFERENCES legacy_users (id) ON DELETE SET NULL, \n\tFOREIGN KEY(root_id) REFERENCES categories (id) ON DELETE RESTRICT, \n\tUNIQUE (access_token), \n\tCONSTRAINT ck_exams_duration_positive CHECK (duration_seconds > 0), \n\tCONSTRAINT ck_exams_max_attempts_positive CHECK (max_attempts IS NULL OR max_attempts > 0), \n\tCONSTRAINT exam_mode CHECK (exam_mode IN ('PRACTICE', 'SCHEDULED')), \n\tCONSTRAINT question_source CHECK (question_source IN ('FIXED', 'MATRIX')), \n\tCONSTRAINT exam_visibility CHECK (visibility IN ('PUBLIC', 'PERSONAL', 'PRIVATE')), \n\tCONSTRAINT exam_origin_type CHECK (origin_type IN ('PUBLIC_CRAWLED', 'ORIGINAL')), \n\tCONSTRAINT exam_access_tier CHECK (access_tier IN ('FREE', 'PRO'))\n)",
    "CREATE INDEX ix_exams_access_tier ON exams (access_tier)",
    "CREATE INDEX ix_exams_category_id ON exams (category_id)",
    "CREATE INDEX ix_exams_root_id ON exams (root_id)",
    "CREATE INDEX ix_exams_visibility ON exams (visibility)",
    "CREATE TABLE import_jobs (\n\tid SERIAL NOT NULL, \n\tcreated_by INTEGER, \n\toriginal_filename VARCHAR(300) NOT NULL, \n\tstored_path VARCHAR(300) NOT NULL, \n\tsolution_stored_path VARCHAR(300), \n\tstatus VARCHAR(20) NOT NULL, \n\tstage VARCHAR(200), \n\tprogress_done INTEGER DEFAULT '0' NOT NULL, \n\tprogress_total INTEGER DEFAULT '0' NOT NULL, \n\tpage_count INTEGER DEFAULT '0' NOT NULL, \n\troot_id INTEGER NOT NULL, \n\tcategory_id INTEGER NOT NULL, \n\tdefault_difficulty VARCHAR(20) NOT NULL, \n\taccess_tier VARCHAR(20) DEFAULT 'FREE' NOT NULL, \n\torigin_type VARCHAR(20) DEFAULT 'PUBLIC_CRAWLED' NOT NULL, \n\tdrafts JSONB DEFAULT '[]' NOT NULL, \n\tdoc_type VARCHAR(50), \n\tknowledge_article_data JSONB, \n\tpurpose VARCHAR(20) DEFAULT 'BANK' NOT NULL, \n\tversions INTEGER DEFAULT '0' NOT NULL, \n\tvariants JSONB DEFAULT '[]' NOT NULL, \n\terror TEXT, \n\tmodels_used VARCHAR(200), \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tstarted_at TIMESTAMP WITH TIME ZONE, \n\tfinished_at TIMESTAMP WITH TIME ZONE, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(created_by) REFERENCES legacy_users (id) ON DELETE SET NULL, \n\tFOREIGN KEY(root_id) REFERENCES categories (id) ON DELETE RESTRICT, \n\tCONSTRAINT job_status CHECK (status IN ('QUEUED', 'PROCESSING', 'DONE', 'FAILED')), \n\tCONSTRAINT difficulty CHECK (default_difficulty IN ('RECOGNITION', 'UNDERSTANDING', 'APPLICATION', 'ADVANCED_APPLICATION', 'HSG')), \n\tCONSTRAINT job_access_tier CHECK (access_tier IN ('FREE', 'PRO')), \n\tCONSTRAINT job_origin_type CHECK (origin_type IN ('PUBLIC_CRAWLED', 'ORIGINAL'))\n)",
    "CREATE INDEX ix_import_jobs_queued ON import_jobs (id) WHERE status = 'QUEUED'",
    "CREATE TABLE knowledge_units (\n\tid SERIAL NOT NULL, \n\tparent_id INTEGER, \n\tcategory_id INTEGER, \n\tsubject VARCHAR(50) NOT NULL, \n\tgrade INTEGER NOT NULL, \n\tunit_type VARCHAR(30) NOT NULL, \n\tcode VARCHAR(60), \n\tname VARCHAR(255) NOT NULL, \n\tslug VARCHAR(255), \n\tsort_order INTEGER DEFAULT '0' NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE SET NULL, \n\tFOREIGN KEY(parent_id) REFERENCES knowledge_units (id) ON DELETE CASCADE\n)",
    "CREATE INDEX ix_knowledge_units_category_id ON knowledge_units (category_id)",
    "CREATE UNIQUE INDEX ix_knowledge_units_code ON knowledge_units (code)",
    "CREATE INDEX ix_knowledge_units_grade ON knowledge_units (grade)",
    "CREATE INDEX ix_knowledge_units_parent_id ON knowledge_units (parent_id)",
    "CREATE INDEX ix_knowledge_units_slug ON knowledge_units (slug)",
    "CREATE INDEX ix_knowledge_units_subject ON knowledge_units (subject)",
    "CREATE TABLE exam_attempts (\n\tid SERIAL NOT NULL, \n\tuser_id INTEGER NOT NULL, \n\texam_id INTEGER NOT NULL, \n\tattempt_no INTEGER NOT NULL, \n\tstatus VARCHAR(20) NOT NULL, \n\tstarted_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\texpires_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tsubmitted_at TIMESTAMP WITH TIME ZONE, \n\tanswers JSONB DEFAULT '{}' NOT NULL, \n\tpaper_snapshot JSONB NOT NULL, \n\ttotal_questions INTEGER NOT NULL, \n\tcorrect_count INTEGER, \n\tscore NUMERIC(5, 2), \n\tgrading_status VARCHAR(20) DEFAULT 'COMPLETE' NOT NULL, \n\tessay_grades JSONB, \n\tgrading_tries INTEGER DEFAULT '0' NOT NULL, \n\tflags JSONB DEFAULT '[]' NOT NULL, \n\tquestion_times JSONB DEFAULT '{}' NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(user_id) REFERENCES legacy_users (id) ON DELETE CASCADE, \n\tFOREIGN KEY(exam_id) REFERENCES exams (id) ON DELETE CASCADE, \n\tCONSTRAINT uq_attempts_user_exam_no UNIQUE (user_id, exam_id, attempt_no), \n\tCONSTRAINT attempt_status CHECK (status IN ('IN_PROGRESS', 'SUBMITTED')), \n\tCONSTRAINT grading_status CHECK (grading_status IN ('COMPLETE', 'PENDING_AI', 'FAILED'))\n)",
    "CREATE INDEX ix_attempts_in_progress_expires ON exam_attempts (expires_at) WHERE status = 'IN_PROGRESS'",
    "CREATE INDEX ix_attempts_user_exam ON exam_attempts (user_id, exam_id)",
    "CREATE TABLE exam_enrollments (\n\texam_id INTEGER NOT NULL, \n\tuser_id INTEGER NOT NULL, \n\tjoined_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (exam_id, user_id), \n\tFOREIGN KEY(exam_id) REFERENCES exams (id) ON DELETE CASCADE, \n\tFOREIGN KEY(user_id) REFERENCES legacy_users (id) ON DELETE CASCADE\n)",
    "CREATE INDEX ix_exam_enrollments_user_id ON exam_enrollments (user_id)",
    "CREATE TABLE knowledge_articles (\n\tid UUID NOT NULL, \n\tknowledge_unit_id INTEGER, \n\tcategory_id INTEGER, \n\ttitle VARCHAR(255) NOT NULL, \n\tsummary_formulas_md TEXT, \n\tmethod_guide_md TEXT, \n\tnotes_and_tips_md TEXT, \n\tworked_examples_json JSONB, \n\tbranded_pdf_url TEXT, \n\tbranded_pdf_path VARCHAR(512), \n\taccess_tier VARCHAR(10) DEFAULT 'FREE' NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE CASCADE, \n\tFOREIGN KEY(knowledge_unit_id) REFERENCES knowledge_units (id) ON DELETE CASCADE\n)",
    "CREATE INDEX ix_knowledge_articles_category_id ON knowledge_articles (category_id)",
    "CREATE INDEX ix_knowledge_articles_knowledge_unit_id ON knowledge_articles (knowledge_unit_id)",
    "CREATE TABLE legacy_questions (\n\tid SERIAL NOT NULL, \n\troot_id INTEGER NOT NULL, \n\tcategory_id INTEGER NOT NULL, \n\tknowledge_unit_id INTEGER, \n\tis_thinking_skill BOOLEAN DEFAULT 'false' NOT NULL, \n\tdifficulty VARCHAR(20) NOT NULL, \n\tquestion_type VARCHAR(20) DEFAULT 'MULTIPLE_CHOICE' NOT NULL, \n\tcontent TEXT NOT NULL, \n\tchoices JSONB NOT NULL, \n\taccepted_answers JSONB, \n\tpoints NUMERIC(5, 2), \n\texplanation TEXT, \n\timage_path VARCHAR(300), \n\tsource_type VARCHAR(20) DEFAULT 'MANUAL' NOT NULL, \n\taccess_tier VARCHAR(20) DEFAULT 'FREE' NOT NULL, \n\torigin_type VARCHAR(20) DEFAULT 'PUBLIC' NOT NULL, \n\tcontent_hash VARCHAR(64), \n\tis_verified BOOLEAN DEFAULT 'true' NOT NULL, \n\tanswer_source VARCHAR(50), \n\texplanation_by_ai BOOLEAN DEFAULT 'false' NOT NULL, \n\tsource_url VARCHAR(500), \n\tembedding VECTOR(768), \n\taudit_status VARCHAR(30) DEFAULT 'PENDING' NOT NULL, \n\tai_attempt_count INTEGER DEFAULT '0' NOT NULL, \n\tfirst_ai_answer VARCHAR(255), \n\tsecond_ai_answer VARCHAR(255), \n\tpending_exam_id INTEGER, \n\tquality_flags JSONB DEFAULT '[]' NOT NULL, \n\ttarget_tags VARCHAR(30)[] DEFAULT '{SGK_KNTT}' NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(root_id) REFERENCES categories (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(knowledge_unit_id) REFERENCES knowledge_units (id) ON DELETE SET NULL, \n\tCONSTRAINT difficulty CHECK (difficulty IN ('RECOGNITION', 'UNDERSTANDING', 'APPLICATION', 'ADVANCED_APPLICATION', 'HSG')), \n\tCONSTRAINT question_type CHECK (question_type IN ('MULTIPLE_CHOICE', 'TRUE_FALSE', 'SHORT_ANSWER', 'ESSAY')), \n\tCONSTRAINT source_type CHECK (source_type IN ('MANUAL', 'FILE_IMPORT', 'AI_UPLOAD', 'CRAWLER')), \n\tCONSTRAINT question_access_tier CHECK (access_tier IN ('FREE', 'PRO')), \n\tCONSTRAINT question_origin_type CHECK (origin_type IN ('PUBLIC', 'AUTHORED'))\n)",
    "CREATE INDEX ix_legacy_questions_access_tier ON legacy_questions (access_tier)",
    "CREATE INDEX ix_legacy_questions_audit_status ON legacy_questions (audit_status)",
    "CREATE INDEX ix_legacy_questions_category_id ON legacy_questions (category_id)",
    "CREATE INDEX ix_legacy_questions_content_hash ON legacy_questions (content_hash)",
    "CREATE INDEX ix_legacy_questions_embedding_hnsw ON legacy_questions USING hnsw (embedding vector_cosine_ops)",
    "CREATE INDEX ix_legacy_questions_is_thinking_skill ON legacy_questions (is_thinking_skill)",
    "CREATE INDEX ix_legacy_questions_knowledge_unit_id ON legacy_questions (knowledge_unit_id)",
    "CREATE INDEX ix_legacy_questions_root_id ON legacy_questions (root_id)",
    "CREATE INDEX ix_legacy_questions_target_tags_gin ON legacy_questions USING gin (target_tags)",
    "CREATE TABLE library_documents (\n\tid SERIAL NOT NULL, \n\ttitle VARCHAR(500) NOT NULL, \n\tkind VARCHAR(20) NOT NULL, \n\tstatus VARCHAR(20) NOT NULL, \n\tfolder_path JSONB NOT NULL, \n\tcategory_id INTEGER, \n\tsource VARCHAR(50) NOT NULL, \n\tsource_file_id VARCHAR(200), \n\tsource_url VARCHAR(1000), \n\tchecksum VARCHAR(64), \n\tfile_url VARCHAR(1000), \n\tauthors VARCHAR(500), \n\tyear INTEGER, \n\tlanguage VARCHAR(10), \n\tstorage_key VARCHAR(300) NOT NULL, \n\tpreview_storage_key VARCHAR(300), \n\taccess_tier VARCHAR(20) DEFAULT 'FREE' NOT NULL, \n\tcontent_markdown TEXT, \n\tmime VARCHAR(120) NOT NULL, \n\tsize INTEGER NOT NULL, \n\tdownloadable BOOLEAN DEFAULT 'false' NOT NULL, \n\tlicense_note VARCHAR(300), \n\timport_job_id INTEGER, \n\tparent_id INTEGER, \n\tpage_from INTEGER, \n\tpage_to INTEGER, \n\texam_id INTEGER, \n\torigin_id INTEGER, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(exam_id) REFERENCES exams (id) ON DELETE SET NULL, \n\tFOREIGN KEY(import_job_id) REFERENCES import_jobs (id) ON DELETE SET NULL, \n\tFOREIGN KEY(origin_id) REFERENCES library_documents (id) ON DELETE SET NULL, \n\tFOREIGN KEY(parent_id) REFERENCES library_documents (id) ON DELETE CASCADE, \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE SET NULL, \n\tUNIQUE (source_file_id), \n\tCONSTRAINT library_kind CHECK (kind IN ('BOOK', 'TOPIC', 'EXAM', 'HSG', 'PAPER', 'OTHER')), \n\tCONSTRAINT library_status CHECK (status IN ('PENDING_REVIEW', 'PUBLISHED', 'HIDDEN')), \n\tCONSTRAINT library_access_tier CHECK (access_tier IN ('FREE', 'PRO'))\n)",
    "CREATE INDEX ix_library_documents_access_tier ON library_documents (access_tier)",
    "CREATE INDEX ix_library_documents_parent_id ON library_documents (parent_id)",
    "CREATE INDEX ix_library_documents_status ON library_documents (status)",
    "CREATE TABLE target_curriculum_mappings (\n\ttarget_id INTEGER NOT NULL, \n\tknowledge_unit_id INTEGER NOT NULL, \n\tallowed_difficulties JSONB NOT NULL, \n\tPRIMARY KEY (target_id, knowledge_unit_id), \n\tFOREIGN KEY(knowledge_unit_id) REFERENCES knowledge_units (id) ON DELETE CASCADE, \n\tFOREIGN KEY(target_id) REFERENCES exam_targets (id) ON DELETE CASCADE\n)",
    "CREATE TABLE answer_keys (\n\tid SERIAL NOT NULL, \n\tcategory_id INTEGER NOT NULL, \n\tcode VARCHAR(10) NOT NULL, \n\tanswers JSONB NOT NULL, \n\tsource_document_id INTEGER, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(source_document_id) REFERENCES library_documents (id) ON DELETE SET NULL, \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE CASCADE, \n\tCONSTRAINT uq_answer_keys_category_code UNIQUE (category_id, code)\n)",
    "CREATE TABLE crawled_questions (\n\tid SERIAL NOT NULL, \n\tsite_id VARCHAR(50) NOT NULL, \n\texternal_id VARCHAR(300) NOT NULL, \n\tdoc_id VARCHAR(80) NOT NULL, \n\tsource_url VARCHAR(500) NOT NULL, \n\tsource_title VARCHAR(500) NOT NULL, \n\tsource_context JSONB DEFAULT '{}' NOT NULL, \n\tquestion_type VARCHAR(20) NOT NULL, \n\tcontent TEXT NOT NULL, \n\tchoices JSONB NOT NULL, \n\taccepted_answers JSONB, \n\texplanation TEXT, \n\texplanation_by_ai BOOLEAN DEFAULT 'false' NOT NULL, \n\tdifficulty_checked BOOLEAN DEFAULT 'false' NOT NULL, \n\tai_provider VARCHAR(30), \n\timage_path VARCHAR(300), \n\timages JSONB NOT NULL, \n\tdifficulty VARCHAR(20) NOT NULL, \n\tcategory_id INTEGER, \n\tsource_hash VARCHAR(64) NOT NULL, \n\tcontent_hash VARCHAR(64) NOT NULL, \n\tstatus VARCHAR(20) NOT NULL, \n\tissues JSONB NOT NULL, \n\tsimilarity NUMERIC(5, 4), \n\tduplicate_of INTEGER, \n\tquestion_id INTEGER, \n\tai_tries INTEGER DEFAULT '0' NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(site_id) REFERENCES crawler_sites (site_id) ON DELETE CASCADE, \n\tFOREIGN KEY(duplicate_of) REFERENCES legacy_questions (id) ON DELETE SET NULL, \n\tFOREIGN KEY(question_id) REFERENCES legacy_questions (id) ON DELETE SET NULL, \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE SET NULL, \n\tCONSTRAINT uq_crawled_questions_site_external UNIQUE (site_id, external_id), \n\tCONSTRAINT question_type CHECK (question_type IN ('MULTIPLE_CHOICE', 'TRUE_FALSE', 'SHORT_ANSWER', 'ESSAY')), \n\tCONSTRAINT difficulty CHECK (difficulty IN ('RECOGNITION', 'UNDERSTANDING', 'APPLICATION', 'ADVANCED_APPLICATION', 'HSG')), \n\tCONSTRAINT crawl_item_status CHECK (status IN ('PENDING_AI', 'READY', 'PUBLISHED', 'DUPLICATE', 'SIMILAR', 'NEEDS_REVIEW', 'REJECTED'))\n)",
    "CREATE INDEX ix_crawled_questions_content_hash ON crawled_questions (content_hash)",
    "CREATE INDEX ix_crawled_questions_status ON crawled_questions (status)",
    "CREATE TABLE exam_questions (\n\texam_id INTEGER NOT NULL, \n\tquestion_id INTEGER NOT NULL, \n\tposition INTEGER NOT NULL, \n\tPRIMARY KEY (exam_id, question_id), \n\tFOREIGN KEY(question_id) REFERENCES legacy_questions (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(exam_id) REFERENCES exams (id) ON DELETE CASCADE\n)",
    "CREATE TABLE library_views (\n\tid SERIAL NOT NULL, \n\tuser_id INTEGER NOT NULL, \n\tdocument_id INTEGER NOT NULL, \n\tday DATE NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(document_id) REFERENCES library_documents (id) ON DELETE CASCADE, \n\tFOREIGN KEY(user_id) REFERENCES legacy_users (id) ON DELETE CASCADE, \n\tCONSTRAINT uq_library_views_user_day_doc UNIQUE (user_id, day, document_id)\n)",
    "CREATE TABLE question_categories (\n\tquestion_id INTEGER NOT NULL, \n\tcategory_id INTEGER NOT NULL, \n\tPRIMARY KEY (question_id, category_id), \n\tFOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE CASCADE, \n\tFOREIGN KEY(question_id) REFERENCES legacy_questions (id) ON DELETE CASCADE\n)",
    "CREATE INDEX ix_question_categories_category_id ON question_categories (category_id)",
    "CREATE TABLE question_target_tags (\n\tquestion_id INTEGER NOT NULL, \n\ttarget_id INTEGER NOT NULL, \n\tPRIMARY KEY (question_id, target_id), \n\tFOREIGN KEY(question_id) REFERENCES legacy_questions (id) ON DELETE CASCADE, \n\tFOREIGN KEY(target_id) REFERENCES exam_targets (id) ON DELETE CASCADE\n)",
    "CREATE INDEX ix_question_target_tags_target_id ON question_target_tags (target_id)",
)


def _present(bind) -> list[str]:
    rows = bind.execute(
        sa.text("SELECT relname FROM pg_class WHERE relkind IN ('r', 'p') AND relname = ANY(:t)"),
        {"t": list(LEGACY_TABLES_IN_ORDER)},
    ).scalars()
    found = set(rows)
    return [t for t in LEGACY_TABLES_IN_ORDER if t in found]


def nonempty_tables(bind) -> dict[str, int]:
    out = {}
    for table in _present(bind):
        n = bind.execute(sa.text(f'SELECT count(*) FROM "{table}"')).scalar_one()
        if n:
            out[table] = int(n)
    return out


def upgrade() -> None:
    bind = op.get_bind()
    present = _present(bind)
    if not present:
        return
    filled = nonempty_tables(bind)
    if filled:
        proof = os.environ.get(BACKUP_ENV, "").strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", proof) is None:
            raise RuntimeError(
                "Pha 4 refused: V1 tables still hold rows "
                + ", ".join(f"{t}={n}" for t, n in filled.items())
                + f". Take a pg_dump of them, check the backfill (v1_reconcile_report --phase post), then set "
                f"{BACKUP_ENV} to the dump's SHA-256 and run again."
            )
    # RESTRICT (the default), never CASCADE: an unknown dependent object must stop the drop, not vanish with it
    op.execute("DROP TABLE " + ", ".join(f'"{t}"' for t in present) + " RESTRICT")


def downgrade() -> None:
    bind = op.get_bind()
    if _present(bind):
        raise RuntimeError("Pha 4 downgrade: some V1 tables already exist; restore by hand from the pg_dump")
    for statement in RECREATE_DDL:
        op.execute(statement)
    for table in LEGACY_TABLES_IN_ORDER:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO ulp_app_rw')
    for (seq,) in bind.execute(
        sa.text(
            "SELECT s.relname FROM pg_class s JOIN pg_depend d ON d.objid = s.oid AND d.deptype = 'a' "
            "JOIN pg_class t ON t.oid = d.refobjid WHERE s.relkind = 'S' AND t.relname = ANY(:t)"
        ),
        {"t": list(LEGACY_TABLES_IN_ORDER)},
    ):
        op.execute(f'GRANT SELECT, USAGE ON SEQUENCE "{seq}" TO ulp_app_rw')
