"""Scoring contracts (spec section 5.2).

Only stdlib and pydantic may be imported here (app.contracts is a leaf package).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class NumericParsePolicy(BaseModel):
    """Policy for parsing short numeric answers (Part III THPTQG 2025+).

    Guards against Vietnamese thousand-separator ambiguity (e.g. ``1.000``).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    decimal_sep: Literal["COMMA_OR_DOT", "COMMA_ONLY", "DOT_ONLY"] = "COMMA_OR_DOT"
    allow_thousand_sep: bool = False
    max_chars: int = Field(default=4, ge=1, le=12)
    tolerance: Decimal = Field(default=Decimal("0.01"), ge=Decimal("0"))


# --- IELTS bands (GĐ 2A) -------------------------------------------------------------------------------------------

IELTS_BAND_MIN = Decimal("0.0")
IELTS_BAND_MAX = Decimal("9.0")
IELTS_BAND_STEP = Decimal("0.5")


def round_ielts_band(value: Decimal | float | int | str) -> Decimal:
    """An average rounded the IELTS way: to the nearest half band, a quarter rounding up (6.25 -> 6.5, 6.75 -> 7.0,
    6.1 -> 6.0), within 0.0..9.0."""
    raw = Decimal(str(value))
    whole = raw.to_integral_value(rounding="ROUND_FLOOR")
    fraction = raw - whole
    if fraction < Decimal("0.25"):
        band = whole
    elif fraction < Decimal("0.75"):
        band = whole + IELTS_BAND_STEP
    else:
        band = whole + 1
    return min(IELTS_BAND_MAX, max(IELTS_BAND_MIN, band)).quantize(Decimal("0.0"))
