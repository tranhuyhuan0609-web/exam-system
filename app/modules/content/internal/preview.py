"""B01 preview: at most the first 2 pages of a published document, for whoever can see the content item.

The PDF of a content version is its `branded_asset_id`, else the first PDF among its `content_assets`. A stored
preview (`preview_asset_id`) is served as it is; otherwise the 2 pages are cut from the PDF when asked (pypdfium2,
milliseconds) with a "preview" banner (`app.infrastructure.pdf_typesetter.slice_pdf_preview`). The full PDF is never
returned here, whatever the item's `access_tier`: a FREE account sees the preview of a paid document, a paying one
gets the full file through the signed asset URL as before.

Two steps: `locate_content_preview` reads the rows in the caller's transaction; `build_content_preview` reads the
bytes from storage and cuts them, with no transaction open.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.pdf_engine import PDFEngineError
from app.infrastructure.pdf_typesetter import PREVIEW_MAX_PAGES, slice_pdf_preview
from app.modules.assets.public import AssetLocation, AssetNotFoundError, fetch_asset_bytes, locate_asset

PDF_MIME = "application/pdf"


class ContentPreviewNotFoundError(LookupError):
    """No published version, or it has no PDF that can be read."""


@dataclass(frozen=True, slots=True)
class ContentPreviewSource:
    content_item_id: uuid.UUID
    title: str
    access_tier: str
    location: AssetLocation
    is_stored_preview: bool


@dataclass(frozen=True, slots=True)
class ContentPreview:
    source: ContentPreviewSource
    pdf: bytes
    total_pages: int | None  # None when a stored preview was served


async def locate_content_preview(session: AsyncSession, *, item_id: uuid.UUID) -> ContentPreviewSource:
    row = (
        await session.execute(
            text(
                "SELECT c.access_tier, v.id AS version_id, v.title, v.branded_asset_id, v.preview_asset_id "
                "FROM content_items c JOIN content_versions v ON v.id = c.current_version_id "
                "WHERE c.id = :i AND c.publication_status = 'PUBLISHED'"
            ),
            {"i": item_id},
        )
    ).one_or_none()
    if row is None:
        raise ContentPreviewNotFoundError("content item not found or not published")
    stored = row.preview_asset_id is not None
    asset_id = row.preview_asset_id or row.branded_asset_id
    if asset_id is None:
        asset_id = await session.scalar(
            text(
                "SELECT ca.asset_id FROM content_assets ca JOIN assets a ON a.id = ca.asset_id "
                "WHERE ca.content_version_id = :v AND a.mime_type = :m ORDER BY ca.asset_id LIMIT 1"
            ),
            {"v": row.version_id, "m": PDF_MIME},
        )
    if asset_id is None:
        raise ContentPreviewNotFoundError("this content has no PDF to preview")
    try:
        location = await locate_asset(session, asset_id=asset_id)
    except AssetNotFoundError as exc:
        raise ContentPreviewNotFoundError(str(exc)) from exc
    if location.mime_type != PDF_MIME:
        raise ContentPreviewNotFoundError("the document of this content is not a PDF")
    return ContentPreviewSource(item_id, row.title, row.access_tier, location, stored)


async def build_content_preview(source: ContentPreviewSource, *, max_pages: int = PREVIEW_MAX_PAGES) -> ContentPreview:
    try:
        data = await fetch_asset_bytes(source.location)
    except AssetNotFoundError as exc:
        raise ContentPreviewNotFoundError(str(exc)) from exc
    if source.is_stored_preview:
        return ContentPreview(source, data, None)
    try:
        preview, total = await asyncio.to_thread(slice_pdf_preview, data, max_pages)
    except PDFEngineError as exc:
        raise ContentPreviewNotFoundError(f"the PDF cannot be read: {exc}") from exc
    return ContentPreview(source, preview, total)
