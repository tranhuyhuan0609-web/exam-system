"""FastAPI /api/v1 routes for A01 document import submission, status polling, retry, and cancel."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.datastructures import UploadFile

from app.config import get_settings
from app.modules.ingestion.internal.service import (
    DocumentVersionView,
    DuplicateIdempotencyConflictError,
    ImportJobNotFoundError,
    ImportJobSummary,
    ImportJobView,
    IngestionTransitionError,
    IngestionValidationError,
    cancel_import_job,
    get_import_job,
    list_import_jobs,
    retry_import_job,
    submit_archive_import,
    submit_import,
)
from app.modules.ingestion.internal.state import TERMINAL_JOB_STATUSES
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer, problem_json, verify_actor
from app.platform.pagination import CursorError, resolve_correlation_id
from app.platform.sse import SSE_HEADERS, poll_event_stream
from app.platform.tenancy import DbRole, tenant_transaction

router = APIRouter(prefix="/api/v1/imports", tags=["ingestion"])
# Live progress of an import run (SSE); mounted by app.main next to `router`.
stream_router = APIRouter(prefix="/api/v1/ingestion", tags=["ingestion"])
RUN_STREAM_POLL_SECONDS = 1.0
RUN_STREAM_MAX_SECONDS = 1800.0

# Who may put a file into the import pipeline and see its jobs: the same roles as the exam-import review.
_IMPORT_ROLES = frozenset(
    {"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "REVIEWER", "CONTENT_AUTHOR"}
)



class SubmitImportJsonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str
    content_base64: str
    mime_type: str | None = None
    job_type: Literal["EXAM_IMPORT", "DRIVE_SYNC", "WEB_CRAWL", "REPROCESS_EXTRACTION"] = "EXAM_IMPORT"
    source_id: uuid.UUID | None = None
    external_id: str | None = None
    title: str | None = None
    idempotency_key: str | None = None
    max_attempts: int = 3
    requires_pro: bool = False
    start_immediately: bool = True


class RetryImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str | None = None


class CancelImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = "Cancelled by user"
    event_id: str | None = None


class PipelineStageRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    stage_name: str
    status: str
    worker_version: str | None
    input_ref: str | None
    output_ref: str | None
    started_at: datetime
    finished_at: datetime | None


class DocumentVersionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    source_document_id: uuid.UUID
    source_id: uuid.UUID
    version_no: int
    raw_asset_id: uuid.UUID
    checksum_sha256: str
    page_count: int | None
    mime_type: str
    title: str | None
    created_at: datetime


class ImportJobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    source_id: uuid.UUID | None
    document_version_id: uuid.UUID | None
    job_type: str
    job_status: str
    current_stage: str | None
    idempotency_key: str
    attempt_count: int
    last_error_code: str | None
    last_error_detail: str | None
    metrics_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    stages: list[PipelineStageRunResponse]
    document_version: DocumentVersionResponse | None
    dead_letter_count: int


class ImportJobSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    source_id: uuid.UUID | None
    document_version_id: uuid.UUID | None
    job_type: str
    job_status: str
    current_stage: str | None
    attempt_count: int
    last_error_code: str | None
    title: str | None
    mime_type: str | None
    page_count: int | None
    rights_status: str | None
    exam_import_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ImportJobListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ImportJobSummaryResponse]
    next_cursor: str | None
    has_more: bool
    limit: int


class ArchiveMemberResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archive_path: str
    job_id: uuid.UUID
    job_status: str
    document_version_id: uuid.UUID
    mime_type: str
    is_duplicate: bool


class ArchiveSkippedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archive_path: str
    reason: str


class ArchiveSummaryResponse(BaseModel):
    """What became of a `.zip` upload: one job per file inside (`job` of the response is the first of them)."""

    model_config = ConfigDict(extra="forbid")

    archive_sha256: str
    members: list[ArchiveMemberResponse]
    skipped: list[ArchiveSkippedResponse]
    ignored_entries: int


class SubmitImportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_duplicate: bool
    idempotent_replay: bool
    job: ImportJobResponse
    document_version: DocumentVersionResponse
    archive: ArchiveSummaryResponse | None = None


def _problem_response(
    *,
    code: PlatformErrorCode,
    detail: str,
    request: Request,
    correlation_id: str,
    status_override: int | None = None,
    extensions: dict[str, Any] | None = None,
) -> JSONResponse:
    return problem_json(
        code=code,
        detail=detail,
        instance=request.url.path,
        correlation_id=correlation_id,
        status_override=status_override,
        extensions=extensions,
    )


def _authenticate_actor(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> tuple[ActorContext | None, str, JSONResponse | None]:
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        actor = verify_actor(request, credentials)
    except AuthTokenError as exc:
        return None, correlation_id, _problem_response(
            code=PlatformErrorCode.UNAUTHORIZED,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
        )
    except TenantSpoofingError as exc:
        return None, correlation_id, _problem_response(
            code=PlatformErrorCode.FORBIDDEN,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
        )

    if not ({r.upper() for r in actor.roles} & _IMPORT_ROLES):
        return None, correlation_id, _problem_response(
            code=PlatformErrorCode.FORBIDDEN,
            detail="an author, reviewer or administrator role is required for imports",
            request=request,
            correlation_id=correlation_id,
        )
    return actor, correlation_id, None


def _serialize_doc_version(dv: DocumentVersionView) -> DocumentVersionResponse:
    return DocumentVersionResponse(
        id=dv.id,
        tenant_id=dv.tenant_id,
        source_document_id=dv.source_document_id,
        source_id=dv.source_id,
        version_no=dv.version_no,
        raw_asset_id=dv.raw_asset_id,
        checksum_sha256=dv.checksum_sha256,
        page_count=dv.page_count,
        mime_type=dv.mime_type,
        title=dv.title,
        created_at=dv.created_at,
    )


def _serialize_job(job: ImportJobView) -> ImportJobResponse:
    return ImportJobResponse(
        id=job.id,
        tenant_id=job.tenant_id,
        source_id=job.source_id,
        document_version_id=job.document_version_id,
        job_type=job.job_type,
        job_status=job.job_status,
        current_stage=job.current_stage,
        idempotency_key=job.idempotency_key,
        attempt_count=job.attempt_count,
        last_error_code=job.last_error_code,
        last_error_detail=job.last_error_detail,
        metrics_json=job.metrics_json,
        created_at=job.created_at,
        updated_at=job.updated_at,
        stages=[
            PipelineStageRunResponse(
                id=s.id,
                stage_name=s.stage_name,
                status=s.status,
                worker_version=s.worker_version,
                input_ref=s.input_ref,
                output_ref=s.output_ref,
                started_at=s.started_at,
                finished_at=s.finished_at,
            )
            for s in job.stages
        ],
        document_version=_serialize_doc_version(job.document_version) if job.document_version else None,
        dead_letter_count=job.dead_letter_count,
    )


async def _extract_import_inputs(request: Request) -> tuple[dict[str, Any], bytes]:
    content_type = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise IngestionValidationError("multipart upload requires a 'file' field")
        raw_bytes = await upload.read()
        source_id_raw = form.get("source_id")
        max_attempts_raw = form.get("max_attempts")
        requires_pro_raw = form.get("requires_pro")
        start_immediately_raw = form.get("start_immediately")
        params: dict[str, Any] = {
            "filename": str(form.get("filename") or upload.filename or ""),
            "mime_type": str(form.get("mime_type")) if form.get("mime_type") else None,
            "job_type": str(form.get("job_type") or "EXAM_IMPORT"),
            "source_id": uuid.UUID(str(source_id_raw)) if source_id_raw else None,
            "external_id": str(form.get("external_id")) if form.get("external_id") else None,
            "title": str(form.get("title")) if form.get("title") else None,
            "idempotency_key": str(form.get("idempotency_key")) if form.get("idempotency_key") else None,
            "max_attempts": int(str(max_attempts_raw)) if max_attempts_raw else 3,
            "requires_pro": str(requires_pro_raw).lower() in ("true", "1", "yes") if requires_pro_raw else False,
            "start_immediately": (
                str(start_immediately_raw).lower() not in ("false", "0", "no") if start_immediately_raw else True
            ),
        }
        return params, raw_bytes

    try:
        raw_json = await request.json()
        parsed = SubmitImportJsonRequest.model_validate(raw_json)
        raw_bytes = base64.b64decode(parsed.content_base64, validate=True)
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError, binascii.Error, ValueError) as exc:
        raise IngestionValidationError(f"invalid import request payload: {exc}") from exc

    return {
        "filename": parsed.filename,
        "mime_type": parsed.mime_type,
        "job_type": parsed.job_type,
        "source_id": parsed.source_id,
        "external_id": parsed.external_id,
        "title": parsed.title,
        "idempotency_key": parsed.idempotency_key,
        "max_attempts": parsed.max_attempts,
        "requires_pro": parsed.requires_pro,
        "start_immediately": parsed.start_immediately,
    }, raw_bytes


@router.post("")
async def post_submit_import(
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    actor, correlation_id, err = _authenticate_actor(request, credentials)
    if err is not None:
        return err
    assert actor is not None

    try:
        params, raw_bytes = await _extract_import_inputs(request)
    except (IngestionValidationError, ValueError) as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
        )

    idem_header = request.headers.get("idempotency-key")
    eff_idem_key = params["idempotency_key"] or (idem_header.strip() if idem_header else None)

    archive_summary: ArchiveSummaryResponse | None = None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            if str(params["filename"]).strip().lower().endswith(".zip"):
                if params["mime_type"] is not None and params["mime_type"].strip().lower() != "application/zip":
                    raise IngestionValidationError(
                        f"declared mime_type {params['mime_type']!r} does not match detected 'application/zip'"
                    )
                archive = await submit_archive_import(
                    session,
                    tenant_id=actor.tenant_id,
                    raw_bytes=raw_bytes,
                    filename=params["filename"],
                    job_type=params["job_type"],
                    source_id=params["source_id"],
                    title=params["title"],
                    idempotency_key=eff_idem_key,
                    max_attempts=params["max_attempts"],
                    requires_pro=params["requires_pro"],
                    start_immediately=params["start_immediately"],
                    correlation_id=correlation_id,
                )
                result = archive.members[0].result
                archive_summary = ArchiveSummaryResponse(
                    archive_sha256=archive.archive_sha256,
                    members=[
                        ArchiveMemberResponse(
                            archive_path=m.archive_path,
                            job_id=m.result.job.id,
                            job_status=m.result.job.job_status,
                            document_version_id=m.result.document_version.id,
                            mime_type=m.result.document_version.mime_type,
                            is_duplicate=m.result.is_duplicate,
                        )
                        for m in archive.members
                    ],
                    skipped=[
                        ArchiveSkippedResponse(archive_path=k.archive_path, reason=k.reason) for k in archive.skipped
                    ],
                    ignored_entries=archive.ignored_entries,
                )
                result = replace(result, is_duplicate=archive.is_duplicate, idempotent_replay=archive.idempotent_replay)
            else:
                result = await submit_import(
                    session,
                    tenant_id=actor.tenant_id,
                    raw_stream=raw_bytes,
                    filename=params["filename"],
                    mime_type=params["mime_type"],
                    job_type=params["job_type"],
                    source_id=params["source_id"],
                    external_id=params["external_id"],
                    title=params["title"],
                    idempotency_key=eff_idem_key,
                    max_attempts=params["max_attempts"],
                    requires_pro=params["requires_pro"],
                    start_immediately=params["start_immediately"],
                    correlation_id=correlation_id,
                )
    except DuplicateIdempotencyConflictError as exc:
        return _problem_response(
            code=PlatformErrorCode.PAYLOAD_HASH_MISMATCH,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
        )
    except IngestionValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
        )

    payload = SubmitImportResponse(
        is_duplicate=result.is_duplicate,
        idempotent_replay=result.idempotent_replay,
        job=_serialize_job(result.job),
        document_version=_serialize_doc_version(result.document_version),
        archive=archive_summary,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK if result.is_duplicate else status.HTTP_201_CREATED,
        content=jsonable_encoder(payload),
        headers={"X-Correlation-Id": correlation_id},
    )


def _serialize_summary(item: ImportJobSummary) -> ImportJobSummaryResponse:
    return ImportJobSummaryResponse(**{f: getattr(item, f) for f in ImportJobSummaryResponse.model_fields})


JobStatusName = Literal["QUEUED", "RUNNING", "COMPLETED", "FAILED", "DEAD_LETTER", "CANCELLED"]
JobTypeName = Literal["EXAM_IMPORT", "DRIVE_SYNC", "WEB_CRAWL", "REPROCESS_EXTRACTION"]


@router.get("", response_model=ImportJobListResponse)
async def get_import_list(
    request: Request,
    job_status: Annotated[JobStatusName | None, Query()] = None,
    job_type: Annotated[JobTypeName | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    """The tenant's latest import jobs with their status, stage and file; open one with `GET /imports/{id}`."""
    actor, correlation_id, err = _authenticate_actor(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            page = await list_import_jobs(
                session,
                tenant_id=actor.tenant_id,
                cursor_secret=get_settings().secret_key,
                job_status=job_status,
                job_type=job_type,
                limit=limit,
                cursor=cursor,
            )
    except (CursorError, IngestionValidationError, ValueError) as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR, detail=str(exc), request=request, correlation_id=correlation_id
        )
    payload = ImportJobListResponse(
        items=[_serialize_summary(i) for i in page.items],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
        limit=page.limit,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(payload),
        headers={"X-Correlation-Id": correlation_id},
    )


@router.get("/{job_id}")
async def get_import_status(
    job_id: uuid.UUID,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    actor, correlation_id, err = _authenticate_actor(request, credentials)
    if err is not None:
        return err
    assert actor is not None

    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            job = await get_import_job(session, tenant_id=actor.tenant_id, job_id=job_id)
    except ImportJobNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(_serialize_job(job)),
        headers={"X-Correlation-Id": correlation_id},
    )


@router.post("/{job_id}/retry")
async def post_retry_import(
    job_id: uuid.UUID,
    request: Request,
    body: RetryImportRequest | None = None,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    actor, correlation_id, err = _authenticate_actor(request, credentials)
    if err is not None:
        return err
    assert actor is not None

    req_body = body or RetryImportRequest()
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            job = await retry_import_job(
                session,
                tenant_id=actor.tenant_id,
                job_id=job_id,
                event_id=req_body.event_id,
                correlation_id=correlation_id,
            )
    except ImportJobNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
        )
    except IngestionTransitionError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
            extensions={"transition_code": exc.code},
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(_serialize_job(job)),
        headers={"X-Correlation-Id": correlation_id},
    )


@router.post("/{job_id}/cancel")
async def post_cancel_import(
    job_id: uuid.UUID,
    request: Request,
    body: CancelImportRequest | None = None,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    actor, correlation_id, err = _authenticate_actor(request, credentials)
    if err is not None:
        return err
    assert actor is not None

    req_body = body or CancelImportRequest()
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            job = await cancel_import_job(
                session,
                tenant_id=actor.tenant_id,
                job_id=job_id,
                reason=req_body.reason,
                event_id=req_body.event_id,
                correlation_id=correlation_id,
            )
    except ImportJobNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
        )
    except IngestionTransitionError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            request=request,
            correlation_id=correlation_id,
            extensions={"transition_code": exc.code},
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(_serialize_job(job)),
        headers={"X-Correlation-Id": correlation_id},
    )


def run_progress_snapshot(job: ImportJobView) -> dict[str, Any]:
    """The job as `GET /api/v1/imports/{id}` shows it, plus a step summary for a progress bar."""
    stages = [{"stage_name": s.stage_name, "status": s.status} for s in job.stages]
    done = sum(1 for s in job.stages if s.status in ("COMPLETED", "SKIPPED"))
    return {
        "run": jsonable_encoder(_serialize_job(job)),
        "progress": {
            "current_stage": job.current_stage,
            "stages_done": done,
            "stages_seen": len(stages),
            "failed_stage": next((s["stage_name"] for s in stages if s["status"] == "FAILED"), None),
            "is_terminal": job.job_status in {str(s) for s in TERMINAL_JOB_STATUSES},
        },
    }


@stream_router.get("/runs/{run_id}/stream")
async def get_ingestion_run_stream(run_id: uuid.UUID, request: Request, credentials: OptionalBearer = None) -> Any:
    """`text/event-stream` of an import run (PDF extraction) step by step: event `progress` on every change, then
    `end` once the run is COMPLETED / DEAD_LETTER / CANCELLED (a FAILED run may still be retried, so the stream stays
    open). Same roles and tenant RLS as the status route; each poll is its own short transaction."""
    actor, correlation_id, err = _authenticate_actor(request, credentials)
    if err is not None:
        return err
    assert actor is not None

    async def load() -> dict[str, Any] | None:
        try:
            async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
                job = await get_import_job(session, tenant_id=actor.tenant_id, job_id=run_id)
        except ImportJobNotFoundError:
            return None
        return run_progress_snapshot(job)

    if await load() is None:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=f"import run {run_id} not found",
            request=request,
            correlation_id=correlation_id,
        )
    return StreamingResponse(
        poll_event_stream(
            load,
            event="progress",
            is_disconnected=request.is_disconnected,
            interval_seconds=RUN_STREAM_POLL_SECONDS,
            max_seconds=RUN_STREAM_MAX_SECONDS,
            is_final=lambda snapshot: bool(snapshot["progress"]["is_terminal"]),
        ),
        media_type="text/event-stream",
        headers={**SSE_HEADERS, "X-Correlation-Id": correlation_id},
    )
