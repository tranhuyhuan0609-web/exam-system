"""Public Google Drive folder listing & resilient binary download without OAuth/API key."""

from __future__ import annotations

import asyncio
import html
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

EMBEDDED_FOLDER_URL = "https://drive.google.com/embeddedfolderview?id={folder_id}#list"
DOWNLOAD_URL = "https://drive.google.com/uc?export=download&id={file_id}"
USERCONTENT_DOWNLOAD_URL = "https://drive.usercontent.google.com/download"

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOC_MIME = "application/msword"
FOLDER_MIME = "application/vnd.google-apps.folder"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
RAR_MIME = "application/vnd.rar"
ZIP_MIME = "application/zip"

_DEFAULT_MAX_BYTES = 40 * 1024 * 1024
_USER_AGENT = "H2Edu-DriveHarvest/1.0 (+https://h2edu.vn)"

_ENTRY_RE = re.compile(
    r'<div[^>]+class="flip-entry"[^>]+id="entry-(?P<id>[A-Za-z0-9_-]{10,})"[^>]*>'
    r'.*?<a[^>]+href="(?P<href>[^"]+)"[^>]*>.*?'
    r'<div[^>]+class="flip-entry-title"[^>]*>(?P<title>.*?)</div>',
    re.S | re.I,
)
_FORM_ACTION_RE = re.compile(r'<form[^>]+action="(?P<action>[^"]+)"', re.I)
_HIDDEN_INPUT_RE = re.compile(r'<input[^>]+type="hidden"[^>]+name="(?P<name>[^"]+)"[^>]+value="(?P<val>[^"]*)"', re.I)

_EXT_TO_MIME = {
    ".pdf": PDF_MIME,
    ".docx": DOCX_MIME,
    ".doc": DOC_MIME,
    ".pptx": PPTX_MIME,
    ".rar": RAR_MIME,
    ".zip": ZIP_MIME,
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain",
}


@dataclass(frozen=True, slots=True)
class PublicDriveEntry:
    """Single item discovered inside a public Google Drive folder tree."""

    id: str
    name: str
    is_folder: bool
    mime_type: str
    folder_path: str = "/"


class PublicDriveError(RuntimeError):
    """Raised when public Google Drive listing or download fails after retries."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def infer_mime_from_name(name: str, *, is_folder: bool = False) -> str:
    if is_folder:
        return FOLDER_MIME
    lower = name.strip().lower()
    for ext, mime in _EXT_TO_MIME.items():
        if lower.endswith(ext):
            return mime
    return "application/octet-stream"


def infer_mime_from_bytes(raw: bytes, fallback_name: str = "") -> str:
    if raw.startswith(b"%PDF-"):
        return PDF_MIME
    if raw[:4] == b"PK\x03\x04":
        # Distinguish DOCX from PPTX/XLSX/ZIP by OOXML markers inside zip central directory/header bytes.
        if b"word/document.xml" in raw or b"word/" in raw[:4096]:
            return DOCX_MIME
        if b"ppt/" in raw[:4096]:
            return PPTX_MIME
        if fallback_name.lower().endswith(".docx"):
            return DOCX_MIME
        return ZIP_MIME
    return infer_mime_from_name(fallback_name, is_folder=False)


def parse_embedded_folder_html(html_text: str, *, folder_path: str = "/") -> list[PublicDriveEntry]:
    """Parse Google Drive `embeddedfolderview` HTML into sorted file & folder entries."""
    seen: set[str] = set()
    entries: list[PublicDriveEntry] = []
    for match in _ENTRY_RE.finditer(html_text):
        fid = match.group("id").strip()
        if fid in seen:
            continue
        seen.add(fid)
        href = html.unescape(match.group("href"))
        title = html.unescape(re.sub(r"<[^>]+>", "", match.group("title"))).strip()
        if not title:
            continue
        is_folder = "/folders/" in href or "drive.google.com/drive/folders" in href
        entries.append(
            PublicDriveEntry(
                id=fid,
                name=title,
                is_folder=is_folder,
                mime_type=infer_mime_from_name(title, is_folder=is_folder),
                folder_path=folder_path,
            )
        )
    return entries


def _extract_confirm_download(html_text: str, file_id: str) -> tuple[str, dict[str, str]] | None:
    """Parse Drive's virus-scan warning HTML form to obtain `(action_url, params)`."""
    action_match = _FORM_ACTION_RE.search(html_text)
    if action_match:
        action = html.unescape(action_match.group("action"))
        params = {
            html.unescape(m.group("name")): html.unescape(m.group("val"))
            for m in _HIDDEN_INPUT_RE.finditer(html_text)
        }
        if "id" not in params:
            params["id"] = file_id
        if "export" not in params:
            params["export"] = "download"
        return action, params
    # Fallback regex for confirm=<code> links when Drive renders an anchor instead of a form.
    confirm_match = re.search(r"[?&]confirm=([0-9A-Za-z_-]+)", html_text)
    if confirm_match:
        return USERCONTENT_DOWNLOAD_URL, {
            "id": file_id,
            "export": "download",
            "confirm": confirm_match.group(1),
        }
    return None


class PublicDriveClient:
    """Read-only HTTP client for public Google Drive shared folders (no OAuth or API key needed)."""

    def __init__(
        self,
        *,
        transport: Any = None,
        timeout_seconds: float = 90.0,
        max_retries: int = 3,
    ) -> None:
        self.transport = transport
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(1, max_retries)

    async def _get_with_retry(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                if client is not None:
                    resp = await client.get(url, params=params)
                else:
                    async with httpx.AsyncClient(
                        transport=self.transport,
                        timeout=self.timeout_seconds,
                        follow_redirects=True,
                        headers={"User-Agent": _USER_AGENT},
                    ) as owned:
                        resp = await owned.get(url, params=params)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt + 1 < self.max_retries:
                    await asyncio.sleep(0.8 * (2**attempt))
                    continue
                return resp
            except (httpx.ReadError, httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ConnectError) as exc:
                last_exc = exc
                if attempt + 1 < self.max_retries:
                    await asyncio.sleep(0.8 * (2**attempt))
        raise PublicDriveError("PUBLIC_DRIVE_NETWORK_ERROR", f"Drive request failed: {last_exc}")

    async def list_folder(
        self,
        folder_id: str,
        *,
        folder_path: str = "/",
        recursive: bool = False,
        max_depth: int = 3,
        limit: int = 1000,
    ) -> list[PublicDriveEntry]:
        """List files in a public folder, optionally descending into subfolders up to `max_depth`."""
        files: list[PublicDriveEntry] = []
        wave: list[tuple[str, str, int]] = [(folder_id, folder_path.rstrip("/") or "/", 0)]
        visited_folders: set[str] = set()
        sem = asyncio.Semaphore(8)

        async with httpx.AsyncClient(
            transport=self.transport,
            timeout=self.timeout_seconds,
            follow_redirects=True,
            headers={"User-Agent": _USER_AGENT},
        ) as client:

            async def _fetch(cur_id: str) -> httpx.Response:
                async with sem:
                    return await self._get_with_retry(
                        EMBEDDED_FOLDER_URL.format(folder_id=cur_id),
                        client=client,
                    )

            while wave and len(files) < limit:
                batch: list[tuple[str, str, int]] = []
                for cur_id, cur_path, depth in wave:
                    if cur_id in visited_folders:
                        continue
                    visited_folders.add(cur_id)
                    batch.append((cur_id, cur_path, depth))
                wave = []
                if not batch:
                    break

                responses = await asyncio.gather(*(_fetch(fid) for fid, _, _ in batch), return_exceptions=True)
                for (cur_id, cur_path, depth), resp in zip(batch, responses, strict=True):
                    if len(files) >= limit:
                        break
                    if isinstance(resp, Exception):
                        if cur_id == folder_id:
                            raise resp
                        continue
                    if resp.status_code != 200:
                        if cur_id == folder_id:
                            raise PublicDriveError(
                                "PUBLIC_DRIVE_LIST_FAILED",
                                f"Public Drive folder {cur_id} returned HTTP {resp.status_code}",
                            )
                        continue

                    entries = parse_embedded_folder_html(resp.text, folder_path=cur_path)
                    for entry in entries:
                        if entry.is_folder:
                            if recursive and depth < max_depth:
                                sub_path = f"{cur_path}/{entry.name}" if cur_path != "/" else f"/{entry.name}"
                                wave.append((entry.id, sub_path, depth + 1))
                        else:
                            files.append(entry)
                            if len(files) >= limit:
                                break
        return files

    async def download(self, file_id: str, *, max_bytes: int = _DEFAULT_MAX_BYTES) -> bytes:
        """Download binary bytes of a public Drive file, handling virus-scan confirm HTML forms."""
        resp = await self._get_with_retry(DOWNLOAD_URL.format(file_id=file_id))
        if resp.status_code != 200:
            raise PublicDriveError(
                "PUBLIC_DRIVE_DOWNLOAD_FAILED",
                f"Public Drive file {file_id} returned HTTP {resp.status_code}",
            )
        ctype = resp.headers.get("content-type", "").lower()
        if "text/html" in ctype or resp.content.lstrip()[:15].lower().startswith(b"<!doctype html"):
            confirm = _extract_confirm_download(resp.text, file_id)
            if confirm is None:
                raise PublicDriveError(
                    "PUBLIC_DRIVE_HTML_BLOCKED",
                    f"Public Drive returned HTML confirmation without token for {file_id}",
                )
            action_url, params = confirm
            parsed = urlparse(action_url)
            base_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed.scheme else USERCONTENT_DOWNLOAD_URL
            if parsed.query:
                for k, vals in parse_qs(parsed.query).items():
                    if vals and k not in params:
                        params[k] = vals[0]
            resp = await self._get_with_retry(base_url, params=params)
            if resp.status_code != 200 or "text/html" in resp.headers.get("content-type", "").lower():
                raise PublicDriveError(
                    "PUBLIC_DRIVE_DOWNLOAD_FAILED",
                    f"Public Drive confirm download failed for {file_id}: HTTP {resp.status_code}",
                )
        raw = resp.content
        if len(raw) > max_bytes:
            raise PublicDriveError(
                "DRIVE_FILE_TOO_LARGE",
                f"Public Drive file {file_id} is {len(raw)} bytes (limit {max_bytes})",
            )
        return raw
