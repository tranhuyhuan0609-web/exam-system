"""Virus scan of uploaded bytes through ClamAV's `clamd` daemon (TCP `INSTREAM`), fail-closed.

`CLAMAV_MODE=clamd` (the default, and the only mode allowed outside dev/test): every finalized upload is streamed to
`clamd` at `CLAMAV_HOST:CLAMAV_PORT`. The answer is `CLEAN` (`stream: OK`) or `INFECTED` (`stream: <name> FOUND`); a
daemon that cannot be reached, times out, refuses the size (`INSTREAM size limit exceeded`) or answers anything else
raises `VirusScanUnavailableError`, and the upload is refused, never accepted unscanned.

`CLAMAV_MODE=disabled` (dev/test only; `Settings` refuses it elsewhere): no daemon is called, the bytes are reported
`CLEAN`, and every skipped scan is logged with a warning so it is never silent. Stdlib only.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from dataclasses import dataclass
from typing import Literal, Protocol

log = logging.getLogger(__name__)

CHUNK_BYTES = 64 * 1024
DEFAULT_TIMEOUT_SECONDS = 30.0

type ScanVerdict = Literal["CLEAN", "INFECTED"]


class VirusScanUnavailableError(RuntimeError):
    """The scanner could not give a verdict: the upload must be refused (fail-closed)."""


@dataclass(frozen=True)
class ScanResult:
    verdict: ScanVerdict
    signature: str | None = None  # e.g. "Win.Test.EICAR_HDB-1" when INFECTED
    scanned: bool = True  # False only in CLAMAV_MODE=disabled


class VirusScanner(Protocol):
    async def scan(self, payload: bytes) -> ScanResult: ...


def parse_clamd_reply(reply: bytes) -> ScanResult:
    """`stream: OK` -> CLEAN, `stream: <sig> FOUND` -> INFECTED, anything else (ERROR, empty) -> unavailable."""
    text = reply.rstrip(b"\x00\r\n").decode("utf-8", errors="replace").strip()
    _, _, status = text.partition(": ")
    if not status:
        raise VirusScanUnavailableError(f"unexpected clamd reply: {text[:120]!r}")
    if status == "OK":
        return ScanResult("CLEAN")
    if status.endswith(" FOUND"):
        return ScanResult("INFECTED", signature=status[: -len(" FOUND")].strip() or None)
    raise VirusScanUnavailableError(f"clamd could not scan the upload: {text[:120]!r}")


class ClamdScanner:
    """One short TCP connection per scan (`zINSTREAM`, length-prefixed chunks, a zero-length end marker)."""

    def __init__(self, host: str, port: int, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.host, self.port, self.timeout = host, port, timeout_seconds

    async def _scan(self, payload: bytes) -> bytes:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(b"zINSTREAM\x00")
            for start in range(0, len(payload), CHUNK_BYTES):
                chunk = payload[start : start + CHUNK_BYTES]
                writer.write(struct.pack(">I", len(chunk)) + chunk)
                await writer.drain()
            writer.write(struct.pack(">I", 0))
            await writer.drain()
            return await reader.read(4096)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def scan(self, payload: bytes) -> ScanResult:
        try:
            reply = await asyncio.wait_for(self._scan(payload), timeout=self.timeout)
        except (OSError, TimeoutError) as exc:
            where = f"{self.host}:{self.port}"
            raise VirusScanUnavailableError(f"clamd at {where} unreachable: {type(exc).__name__}") from exc
        return parse_clamd_reply(reply)


class DisabledScanner:
    """Dev/test only: reports CLEAN without scanning, and says so in the log every time."""

    async def scan(self, payload: bytes) -> ScanResult:
        log.warning("virus scan SKIPPED (CLAMAV_MODE=disabled): %d bytes accepted unscanned", len(payload))
        return ScanResult("CLEAN", scanned=False)


CLAMAV_MODES = ("clamd", "disabled")


def get_virus_scanner() -> VirusScanner:
    """The scanner the settings name (`CLAMAV_MODE`, `CLAMAV_HOST`, `CLAMAV_PORT`)."""
    from app.config import get_settings

    settings = get_settings()
    return build_virus_scanner(settings.clamav_mode, settings.clamav_host, settings.clamav_port)


def build_virus_scanner(mode: str, host: str, port: int) -> VirusScanner:
    normalized = mode.strip().lower()
    if normalized == "clamd":
        return ClamdScanner(host, port)
    if normalized == "disabled":
        return DisabledScanner()
    raise ValueError(f"CLAMAV_MODE must be one of {CLAMAV_MODES}, got {mode!r}")
