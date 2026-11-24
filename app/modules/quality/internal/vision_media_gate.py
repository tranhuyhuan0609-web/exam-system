"""Vision Media Gate (Flow 2): Gemini Vision classification + Pillow smart cropping of `stem_json['media']`.

Separates DB I/O cleanly from AI/network work:
1. `load_media_inputs(...)` loads raw asset bytes inside a short read transaction via `assets.public`.
2. `VisionMediaGate.analyze_media(...)` runs Gemini Vision classification (`VALID_DIAGRAM`, `EQUATION_ONLY`,
   `TEXT_DUPLICATE`, `DEFECTIVE_IMAGE`) + Pillow `crop_box_1000` cropping OUTSIDE any DB transaction.
3. The caller persists cropped PNG bytes via `assets.public.register_bronze_asset_from_bytes` in the write txn.
"""

from __future__ import annotations

import io
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.ai_solver import AiProviderError, AiSolver
from app.modules.assets.public import (
    AssetVisibility,
    fetch_asset_bytes,
    locate_asset,
    register_bronze_asset_from_bytes,
)

VISION_LABELS = ("VALID_DIAGRAM", "EQUATION_ONLY", "TEXT_DUPLICATE", "DEFECTIVE_IMAGE")
_PLACEHOLDER_OPT_RE = re.compile(r"(?:xem\s+hình\s+minh\s+họa|xem\s+hình\s+đính\s+kèm|xem\s+ảnh)", re.IGNORECASE)
_MIN_CROP_SIDE = 24


@dataclass(frozen=True, slots=True)
class LoadedMediaAsset:
    """Image bytes prefetched during the short DB read phase."""

    index: int
    asset_id: uuid.UUID
    alt: str
    mime_type: str
    raw_bytes: bytes | None
    original_entry: dict[str, Any]


@dataclass(frozen=True, slots=True)
class PendingCroppedAsset:
    """Cropped diagram PNG awaiting DB/S3 registration in Phase 3."""

    media_pos: int
    filename: str
    png_bytes: bytes
    bbox_note: str


@dataclass(frozen=True, slots=True)
class MediaDecision:
    asset_id: uuid.UUID
    label: str
    kept: bool
    cropped: bool
    reason: str


@dataclass(frozen=True, slots=True)
class VisionGateOutcome:
    """Result of evaluating all images on a DRAFT question outside the DB transaction."""

    kept_media: tuple[dict[str, Any], ...]
    pending_crops: tuple[PendingCroppedAsset, ...]
    stem_text: str
    options: tuple[tuple[str, str], ...]
    had_defective_image: bool
    decisions: tuple[MediaDecision, ...]


def crop_image_box_1000(raw_bytes: bytes, crop_box_1000: Sequence[Any]) -> bytes | None:
    """Crop an image using normalized `[x0, y0, x1, y1]` in `[0..1000]`. Returns PNG bytes if cropped."""
    if not isinstance(crop_box_1000, Sequence) or isinstance(crop_box_1000, (str, bytes)) or len(crop_box_1000) != 4:
        return None
    try:
        x0, y0, x1, y1 = (int(round(float(v))) for v in crop_box_1000)
    except (TypeError, ValueError):
        return None

    x0 = max(0, min(1000, x0))
    y0 = max(0, min(1000, y0))
    x1 = max(0, min(1000, x1))
    y1 = max(0, min(1000, y1))
    if x1 <= x0 or y1 <= y0:
        return None

    # Skip near-full-frame crops (saves re-encoding identical unblemished diagrams).
    if x0 <= 12 and y0 <= 12 and x1 >= 988 and y1 >= 988:
        return None

    with Image.open(io.BytesIO(raw_bytes)) as img:
        w, h = img.size
        px0 = max(0, int(w * x0 / 1000))
        py0 = max(0, int(h * y0 / 1000))
        px1 = min(w, int(w * x1 / 1000))
        py1 = min(h, int(h * y1 / 1000))
        if px1 - px0 < _MIN_CROP_SIDE or py1 - py0 < _MIN_CROP_SIDE:
            return None
        cropped = img.crop((px0, py0, px1, py1))
        out = io.BytesIO()
        cropped.save(out, format="PNG")
        return out.getvalue()


async def load_media_inputs(
    session: AsyncSession,
    media_entries: Sequence[Mapping[str, Any]],
) -> list[LoadedMediaAsset]:
    """Fetch bytes of `stem_json['media']` entries via `assets.public`."""
    loaded: list[LoadedMediaAsset] = []
    for idx, entry in enumerate(media_entries):
        raw_id = entry.get("asset_id")
        try:
            asset_uuid = uuid.UUID(str(raw_id))
        except (TypeError, ValueError):
            continue
        raw_bytes: bytes | None = None
        mime = str(entry.get("mime_type") or "image/png")
        try:
            loc = await locate_asset(session, asset_id=asset_uuid)
            mime = loc.mime_type or mime
            raw_bytes = await fetch_asset_bytes(loc)
        except Exception:
            raw_bytes = None
        loaded.append(
            LoadedMediaAsset(
                index=idx,
                asset_id=asset_uuid,
                alt=str(entry.get("alt") or f"Hình {idx + 1}"),
                mime_type=mime,
                raw_bytes=raw_bytes,
                original_entry=dict(entry),
            )
        )
    return loaded


async def persist_cropped_assets(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    kept_media: Sequence[dict[str, Any]],
    pending_crops: Sequence[PendingCroppedAsset],
    correlation_id: str,
) -> list[dict[str, Any]]:
    """Register cropped PNG assets in Phase 3 and update `asset_id` in `kept_media`."""
    updated = [dict(m) for m in kept_media]
    for crop in pending_crops:
        if 0 <= crop.media_pos < len(updated):
            asset_view, _ = await register_bronze_asset_from_bytes(
                session,
                tenant_id=tenant_id,
                raw_bytes=crop.png_bytes,
                filename=crop.filename,
                mime_type="image/png",
                visibility=AssetVisibility.TENANT_PRIVATE,
                correlation_id=correlation_id,
            )
            updated[crop.media_pos]["asset_id"] = str(asset_view.id)
    for idx, item in enumerate(updated, start=1):
        item["alt"] = f"Hình {idx}"
    return updated


def _build_vision_prompt(
    *,
    stem_text: str,
    options: Sequence[tuple[str, str]],
    image_index: int,
) -> str:
    opts_json = json.dumps([{"key": k, "text": v} for k, v in options], ensure_ascii=False)
    return (
        "Bạn là chuyên gia kiểm định hình ảnh đề thi Toán/Khoa học bằng Gemini Vision.\n"
        f"Ảnh đính kèm là ẢNH #{image_index + 1} trích từ một câu hỏi.\n"
        f"Văn bản câu hỏi hiện có:\n{stem_text}\n\n"
        f"Các phương án hiện có:\n{opts_json}\n\n"
        "Hãy phân loại ảnh vào ĐÚNG 1 trong 4 nhãn sau:\n"
        "1. VALID_DIAGRAM: Hình vẽ hình học, đồ thị hàm số, bảng biến thiên, bảng xét dấu, sơ đồ mạch điện/thí nghiệm "
        "cần thiết cho đề bài. Nếu ảnh bị dính chữ thừa của đề/header/footer xung quanh (`header_bleed`), trả về "
        "`crop_box_1000`: [x0, y0, x1, y1] (tọa độ chuẩn hóa 0..1000 bao sát phần hình vẽ sạch).\n"
        "2. EQUATION_ONLY: Ảnh chỉ chụp một công thức toán/lý/hóa lẻ hoặc đoạn biểu thức ngắn có thể viết lại "
        "bằng LaTeX trong đề bài -> trả về `equation_latex` (bọc $...$).\n"
        "3. TEXT_DUPLICATE: Ảnh chỉ chụp lại đề bài chữ hoặc các phương án A/B/C/D (đặc biệt khi văn bản phương án "
        "hiện tại ghi '(Xem hình minh họa đính kèm)'). Hãy chép lại phương án chuẩn LaTeX vào `transcribed_options` "
        'dạng object `{"A": "...", "B": "...", "C": "...", "D": "..."}` nếu có.\n'
        "4. DEFECTIVE_IMAGE: Ảnh bị mất nét, đen toàn bộ, cắt cụt nghiêm trọng, chỉ là logo/watermark "
        "hoặc rác không đọc được.\n\n"
        "Trả về DUY NHẤT một JSON object theo mẫu:\n"
        "{\n"
        '  "label": "VALID_DIAGRAM" | "EQUATION_ONLY" | "TEXT_DUPLICATE" | "DEFECTIVE_IMAGE",\n'
        '  "crop_box_1000": [x0, y0, x1, y1] | null,\n'
        '  "equation_latex": "..." | null,\n'
        '  "transcribed_options": {"A": "...", ...} | null,\n'
        '  "reason": "Giải thích ngắn"\n'
        "}"
    )


class VisionMediaGate:
    """Classifies, restores formulas/options from, and smart-crops question images."""

    def __init__(self, solver: AiSolver) -> None:
        self.solver = solver

    async def analyze_media(
        self,
        *,
        stem_text: str,
        options: Sequence[tuple[str, str]],
        loaded_assets: Sequence[LoadedMediaAsset],
    ) -> VisionGateOutcome:
        if not loaded_assets:
            return VisionGateOutcome(
                kept_media=(),
                pending_crops=(),
                stem_text=stem_text,
                options=tuple(options),
                had_defective_image=False,
                decisions=(),
            )

        working_stem = stem_text
        opt_map: dict[str, str] = {str(k): str(v) for k, v in options}
        opt_order = [str(k) for k, _ in options]
        kept_media: list[dict[str, Any]] = []
        pending_crops: list[PendingCroppedAsset] = []
        decisions: list[MediaDecision] = []
        had_defective = False

        for asset in loaded_assets:
            if not asset.raw_bytes:
                had_defective = True
                decisions.append(
                    MediaDecision(asset.asset_id, "DEFECTIVE_IMAGE", False, False, "empty_or_unreadable_asset")
                )
                continue

            if not self.solver.has_provider:
                kept_media.append(dict(asset.original_entry))
                decisions.append(MediaDecision(asset.asset_id, "VALID_DIAGRAM", True, False, "no_vision_provider_kept"))
                continue

            prompt = _build_vision_prompt(
                stem_text=working_stem,
                options=list(opt_map.items()),
                image_index=asset.index,
            )
            try:
                verdict, _provider = await self.solver.ask_json(prompt, images=[asset.raw_bytes])
            except AiProviderError:
                kept_media.append(dict(asset.original_entry))
                decisions.append(MediaDecision(asset.asset_id, "VALID_DIAGRAM", True, False, "vision_error_kept"))
                continue

            label = str(verdict.get("label") or "VALID_DIAGRAM").strip().upper()
            if label not in VISION_LABELS:
                label = "VALID_DIAGRAM"
            reason = str(verdict.get("reason") or "")

            if label == "VALID_DIAGRAM":
                crop_box = verdict.get("crop_box_1000")
                cropped_png = crop_image_box_1000(asset.raw_bytes, crop_box) if crop_box else None
                media_pos = len(kept_media)
                entry = dict(asset.original_entry)
                kept_media.append(entry)
                if cropped_png is not None:
                    pending_crops.append(
                        PendingCroppedAsset(
                            media_pos=media_pos,
                            filename=f"cropped_{asset.asset_id.hex[:12]}.png",
                            png_bytes=cropped_png,
                            bbox_note=str(crop_box),
                        )
                    )
                decisions.append(MediaDecision(asset.asset_id, label, True, cropped_png is not None, reason))
                continue

            if label == "EQUATION_ONLY":
                eq = verdict.get("equation_latex")
                if isinstance(eq, str) and eq.strip():
                    eq_clean = eq.strip()
                    if eq_clean not in working_stem:
                        working_stem = f"{working_stem.rstrip()} {eq_clean}".strip()
                decisions.append(
                    MediaDecision(asset.asset_id, label, False, False, reason or "equation_moved_to_latex")
                )
                continue

            if label == "TEXT_DUPLICATE":
                transcribed = verdict.get("transcribed_options")
                if isinstance(transcribed, Mapping):
                    for k, val in transcribed.items():
                        ks = str(k).strip()
                        if ks in opt_map and isinstance(val, str) and val.strip():
                            if _PLACEHOLDER_OPT_RE.search(opt_map[ks]) or not opt_map[ks].strip():
                                opt_map[ks] = val.strip()
                        elif ks and ks not in opt_map and isinstance(val, str) and val.strip():
                            opt_map[ks] = val.strip()
                            opt_order.append(ks)
                decisions.append(MediaDecision(asset.asset_id, label, False, False, reason or "text_duplicate_removed"))
                continue

            # DEFECTIVE_IMAGE
            had_defective = True
            decisions.append(
                MediaDecision(asset.asset_id, "DEFECTIVE_IMAGE", False, False, reason or "defective_image")
            )

        for idx, item in enumerate(kept_media, start=1):
            item["alt"] = f"Hình {idx}"
        rebuilt_options = tuple((k, opt_map[k]) for k in opt_order if k in opt_map)
        return VisionGateOutcome(
            kept_media=tuple(kept_media),
            pending_crops=tuple(pending_crops),
            stem_text=working_stem,
            options=rebuilt_options,
            had_defective_image=had_defective,
            decisions=tuple(decisions),
        )
