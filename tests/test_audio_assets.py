"""GĐ 2A: audio uploads (listening clips). The byte signature of MP3 / M4A / WAV / OGG / WebM is recognised, an MP3
finalizes without a FileSignatureError, a mismatched or fake audio is refused, and the exam-document gates (A01
ingestion, parsers, teacher papers) still refuse audio."""

from __future__ import annotations

import base64
import hashlib
import struct
import uuid

import pytest

from app.platform.file_magic import FileSignatureError, detect_magic_kind, inspect_uploaded_bytes
from tests.test_assets_db import _api_client, _auth_headers
from tests.test_assets_db import tenants as tenants  # noqa: F401  (fixture)


def mp3_id3() -> bytes:
    # ID3v2.4 header (10 bytes, empty tag) + one MPEG-1 Layer III frame header (128 kbps, 44.1 kHz) + padding
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x64" + b"\x00" * 413


def mp3_bare_frame() -> bytes:
    return b"\xff\xfb\x90\x64" + b"\x00" * 413


def m4a() -> bytes:
    return struct.pack(">I", 24) + b"ftypM4A " + b"\x00\x00\x02\x00" + b"M4A isom" + b"\x00" * 64


def wav() -> bytes:
    data = b"\x00\x00" * 64
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16)
    body = b"WAVE" + fmt + b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def ogg() -> bytes:
    return b"OggS\x00\x02" + b"\x00" * 21 + b"\x01\x1e\x01vorbis" + b"\x00" * 32


def webm() -> bytes:
    return b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x84webm" + b"\x00" * 48


@pytest.mark.parametrize(
    ("payload", "kind", "name"),
    [
        (mp3_id3(), "MP3", "nghe.mp3"),
        (mp3_bare_frame(), "MP3", "nghe.mp3"),
        (b"\xff\xf3\x90\x64" + b"\x00" * 413, "MP3", "nghe.mp3"),  # MPEG-2 Layer III, CRC
        (b"\xff\xf2\x90\x64" + b"\x00" * 413, "MP3", "nghe.mp3"),  # MPEG-2 Layer III, no CRC
        (m4a(), "M4A", "part1.m4a"),
        (wav(), "WAV", "giong-doc.wav"),
        (ogg(), "OGG", "clip.ogg"),
        (webm(), "WEBM", "ghi-am.webm"),
    ],
)
def test_audio_signatures_are_recognised_only_where_audio_is_allowed(payload: bytes, kind: str, name: str):
    assert detect_magic_kind(payload) == kind
    verified = inspect_uploaded_bytes(filename=name, raw_bytes=payload, allow_audio=True)
    assert verified.detected_kind == kind and verified.mime_type.startswith("audio/")
    # the exam-document gates are unchanged: audio is not an exam file
    with pytest.raises(FileSignatureError):
        inspect_uploaded_bytes(filename=name, raw_bytes=payload)
    with pytest.raises(FileSignatureError):
        inspect_uploaded_bytes(filename="de-thi.pdf", raw_bytes=payload)


def test_fake_and_mismatched_audio_is_refused():
    # random bytes behind an FF sync, a reserved MPEG layer (AAC ADTS), a JPEG, an HTML page named .mp3
    for fake in (b"\xff\xe0\x00\x00" + b"\x00" * 64, b"\xff\xf1\x50\x80" + b"\x00" * 64, b"not audio at all" * 8):
        with pytest.raises(FileSignatureError):
            detect_magic_kind(fake)
    assert detect_magic_kind(b"\xff\xd8\xff\xe0" + b"\x00" * 64) == "JPEG"
    with pytest.raises(FileSignatureError):
        inspect_uploaded_bytes(filename="clip.mp3", raw_bytes=b"<html><script>x</script></html>", allow_audio=True)
    with pytest.raises(FileSignatureError, match="expected MP3, got WAV"):
        inspect_uploaded_bytes(filename="clip.mp3", raw_bytes=wav(), allow_audio=True)


def _upload(client, headers, payload: bytes, mime: str, filename: str):
    init = client.post(
        "/api/v1/assets/upload-sessions",
        headers=headers,
        json={"mime_type": mime, "sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload),
              "filename": filename, "asset_role": "AUDIO"},
    )  # fmt: skip
    assert init.status_code == 201, init.text
    asset_id = init.json()["asset"]["id"]
    return asset_id, client.post(
        f"/api/v1/assets/{asset_id}/finalize",
        headers=headers,
        json={"scan_status": "CLEAN", "content_base64": base64.b64encode(payload).decode("ascii")},
    )


@pytest.mark.parametrize(
    ("payload", "mime", "filename"),
    [
        (mp3_id3(), "audio/mpeg", "listening-part1.mp3"),
        (m4a(), "audio/mp4", "toeic-p2.m4a"),
        (wav(), "audio/wav", "a.wav"),
    ],
)
def test_an_audio_clip_uploads_and_finalizes(tenants, payload, mime, filename):  # noqa: F811
    tenant, _ = tenants
    client = _api_client()
    headers = _auth_headers(tenant_id=tenant, roles=["TEACHER"], entitlement_tier="TEACHER_PRO")
    _, finalized = _upload(client, headers, payload, mime, filename)
    assert finalized.status_code == 200, finalized.text
    body = finalized.json()
    assert body["session_status"] == "FINALIZED"
    assert body["asset"]["finalized"] is True and body["asset"]["mime_type"] == mime
    assert body["preview_asset"] is None


def test_an_audio_upload_whose_bytes_are_not_the_declared_audio_is_refused(tenants):  # noqa: F811
    tenant, _ = tenants
    client = _api_client()
    headers = _auth_headers(tenant_id=tenant, roles=["TEACHER"], entitlement_tier="TEACHER_PRO")
    _, refused = _upload(client, headers, wav() + uuid.uuid4().bytes, "audio/mpeg", "fake.mp3")
    assert refused.status_code == 422, refused.text
    assert "magic-byte verification failed" in refused.text
