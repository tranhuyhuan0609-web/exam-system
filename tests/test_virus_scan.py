"""ClamAV hook of `POST /api/v1/assets/{id}/finalize`: the server scans the bytes itself through clamd (INSTREAM),
an EICAR test file is refused, a scanner that cannot answer refuses the upload (503, fail-closed), and the dev-only
"disabled" mode is refused by the settings outside dev/test.

The clamd here is a real TCP server speaking the INSTREAM protocol (no daemon needed in CI). The EICAR string is
assembled at run time so this source file is not itself flagged by a desktop antivirus.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import socket
import socketserver
import struct
import threading
from collections.abc import Iterator

import pytest

from app.config import Settings
from app.modules.assets import router as assets_router_module
from app.platform.virus_scan import (
    ClamdScanner,
    DisabledScanner,
    VirusScanUnavailableError,
    build_virus_scanner,
    parse_clamd_reply,
)
from tests.test_assets_db import _api_client, _auth_headers, _make_pdf_bytes
from tests.test_assets_db import tenants as tenants  # noqa: F401  (fixture)

EICAR = ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-" + "TEST-FILE!$H+H*").encode("ascii")


class _FakeClamd(socketserver.BaseRequestHandler):
    """INSTREAM: `zINSTREAM\\0`, then <u32 length><chunk>... until a zero length; answers like clamd does."""

    def handle(self) -> None:
        f = self.request.makefile("rb")
        command = b""
        while not command.endswith(b"\x00"):
            byte = f.read(1)
            if not byte:
                return
            command += byte
        if command != b"zINSTREAM\x00":
            self.request.sendall(b"UNKNOWN COMMAND\x00")
            return
        data = bytearray()
        while True:
            (length,) = struct.unpack(">I", f.read(4))
            if length == 0:
                break
            data += f.read(length)
        self.server.received.append(bytes(data))  # type: ignore[attr-defined]
        reply = b"stream: Win.Test.EICAR_HDB-1 FOUND\x00" if EICAR in data else b"stream: OK\x00"
        self.request.sendall(reply)


@pytest.fixture
def fake_clamd() -> Iterator[socketserver.ThreadingTCPServer]:
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _FakeClamd)
    server.daemon_threads = True
    server.received = []  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --- pure protocol -----------------------------------------------------------------------------------------------


def test_clamd_replies_are_parsed_fail_closed():
    assert parse_clamd_reply(b"stream: OK\x00").verdict == "CLEAN"
    infected = parse_clamd_reply(b"stream: Win.Test.EICAR_HDB-1 FOUND\x00")
    assert infected.verdict == "INFECTED" and infected.signature == "Win.Test.EICAR_HDB-1"
    for reply in (b"INSTREAM size limit exceeded. ERROR\x00", b"stream: Can't allocate memory ERROR\x00", b""):
        with pytest.raises(VirusScanUnavailableError):
            parse_clamd_reply(reply)


def test_clamd_scanner_streams_chunks_and_detects_eicar(fake_clamd):
    host, port = fake_clamd.server_address
    scanner = ClamdScanner(host, port)
    big_clean = b"A" * (200 * 1024)  # several INSTREAM chunks
    assert asyncio.run(scanner.scan(big_clean)).verdict == "CLEAN"
    assert fake_clamd.received[-1] == big_clean
    result = asyncio.run(scanner.scan(b"%PDF-1.4\n" + EICAR))
    assert result.verdict == "INFECTED" and result.signature == "Win.Test.EICAR_HDB-1"


def test_unreachable_clamd_is_unavailable_not_clean():
    scanner = ClamdScanner("127.0.0.1", _closed_port(), timeout_seconds=2)
    with pytest.raises(VirusScanUnavailableError):
        asyncio.run(scanner.scan(EICAR))


def test_disabled_mode_is_dev_test_only(caplog):
    with caplog.at_level("WARNING"):
        result = asyncio.run(DisabledScanner().scan(b"abc"))
    assert result.verdict == "CLEAN" and result.scanned is False
    assert "SKIPPED" in caplog.text
    with pytest.raises(ValueError):
        build_virus_scanner("maybe", "localhost", 3310)
    with pytest.raises(ValueError, match="CLAMAV_MODE"):
        Settings(app_env="production", clamav_mode="disabled", secret_key="x" * 40, key_service_backend="env")
    Settings(app_env="test", clamav_mode="disabled")  # allowed in dev/test


# --- POST /api/v1/assets/{id}/finalize -------------------------------------------------------------------------


def _finalize(client, headers, payload: bytes, *, scan_status: str = "CLEAN"):
    session = client.post(
        "/api/v1/assets/upload-sessions",
        headers=headers,
        json={
            "mime_type": "application/pdf",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "size_bytes": len(payload),
            "filename": "de-thi.pdf",
        },
    )
    assert session.status_code in (200, 201), session.text
    return client.post(
        f"/api/v1/assets/{session.json()['asset']['id']}/finalize",
        headers=headers,
        json={"scan_status": scan_status, "content_base64": base64.b64encode(payload).decode("ascii")},
    )


def test_finalize_scans_on_the_server_and_refuses_eicar(tenants, fake_clamd, monkeypatch):  # noqa: F811
    host, port = fake_clamd.server_address
    monkeypatch.setattr(assets_router_module, "get_virus_scanner", lambda: ClamdScanner(host, port))
    client = _api_client()
    headers = _auth_headers(tenant_id=tenants[0], roles=["TEACHER"])

    clean = _make_pdf_bytes(num_pages=1)
    ok = _finalize(client, headers, clean)
    assert ok.status_code == 200, ok.text
    assert ok.json()["scan_status"] == "CLEAN"
    assert fake_clamd.received[-1] == clean  # the bytes really went to clamd

    # the client claims CLEAN: the server scan still finds the EICAR payload
    infected = _finalize(client, headers, _make_pdf_bytes(num_pages=1) + b"\n%" + EICAR + b"\n")
    assert infected.status_code == 422, infected.text
    assert "INFECTED" in infected.json()["detail"]


def test_finalize_is_refused_when_clamd_is_down(tenants, monkeypatch):  # noqa: F811
    port = _closed_port()
    monkeypatch.setattr(
        assets_router_module, "get_virus_scanner", lambda: ClamdScanner("127.0.0.1", port, timeout_seconds=2)
    )
    resp = _finalize(_api_client(), _auth_headers(tenant_id=tenants[0], roles=["TEACHER"]), _make_pdf_bytes(1))
    assert resp.status_code == 503, resp.text
    assert resp.json()["error_code"] == "VIRUS_SCAN_UNAVAILABLE"
