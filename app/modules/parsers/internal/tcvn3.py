"""TCVN3 (ABC) -> Unicode: Vietnamese typed in a legacy ".Vn" font and read back as Latin-1 ("Mét vËt cã ®iÖn tÝch").

TCVN3 puts the Vietnamese letters on Latin-1 code points, several of which are also ordinary Latin-1 letters used by
Unicode Vietnamese (á, à, ã, é, ê, ó, ô, ú ...). A line is therefore converted only when it holds a character that
only TCVN3 uses there (¸ µ ¶ ® Ö ...) and no letter that only Unicode Vietnamese has (ă đ ơ ư and U+1EA0..U+1EF9),
so a correct line is never touched. Capitals of the ".VnTimeH" fonts look like the small letters and are kept as
they read; the TCVN3 capitals Ă Â Ê Ô Ơ Ư Đ are mapped.
"""

from __future__ import annotations

import re
import unicodedata

_TABLE = {
    "¸": "á", "µ": "à", "¶": "ả", "·": "ã", "¹": "ạ",
    "¨": "ă", "¾": "ắ", "»": "ằ", "¼": "ẳ", "½": "ẵ", "Æ": "ặ",
    "©": "â", "Ê": "ấ", "Ç": "ầ", "È": "ẩ", "É": "ẫ", "Ë": "ậ",
    "®": "đ",
    "Ð": "é", "Ì": "è", "Î": "ẻ", "Ï": "ẽ", "Ñ": "ẹ",
    "ª": "ê", "Õ": "ế", "Ò": "ề", "Ó": "ể", "Ô": "ễ", "Ö": "ệ",
    "Ý": "í", "×": "ì", "Ø": "ỉ", "Ü": "ĩ", "Þ": "ị",
    "ã": "ó", "ß": "ò", "á": "ỏ", "â": "õ", "ä": "ọ",
    "«": "ô", "è": "ố", "å": "ồ", "æ": "ổ", "ç": "ỗ", "é": "ộ",
    "¬": "ơ", "í": "ớ", "ê": "ờ", "ë": "ở", "ì": "ỡ", "î": "ợ",
    "ó": "ú", "ï": "ù", "ñ": "ủ", "ò": "ũ", "ô": "ụ",
    "­": "ư", "ø": "ứ", "õ": "ừ", "ö": "ử", "÷": "ữ", "ù": "ự",
    "ý": "ý", "ú": "ỳ", "û": "ỷ", "ü": "ỹ", "þ": "ỵ",
    "¡": "Ă", "¢": "Â", "£": "Ê", "¤": "Ô", "¥": "Ơ", "¦": "Ư", "§": "Đ",
}  # fmt: skip
_TRANSLATE = str.maketrans(_TABLE)
# characters that, in Vietnamese text, only TCVN3 puts there
_TCVN3_ONLY = re.compile("[¸µ¶·¹¨¾»¼½Æ©ÇÈÉË®ÐÌÎÏÑªÕÒÓÔÖ×ØÜÞßä«åæç¬ëîïñö÷øþ­¡¢£¤¥¦§]")
# letters only Unicode Vietnamese has
_UNICODE_VIET = re.compile("[ăđơưĂĐƠƯẠ-ỹ]")


MIN_DISTINCT_MARKERS = 2


def looks_like_tcvn3(line: str) -> bool:
    """At least two different TCVN3-only characters (a lone "µ" or "®" is a unit or a sign: "5 µF") and none of the
    letters only Unicode Vietnamese has."""
    markers = set(_TCVN3_ONLY.findall(line))
    return len(markers) >= MIN_DISTINCT_MARKERS and not _UNICODE_VIET.search(line)


def repair_tcvn3_text(text: str) -> str:
    """Every TCVN3 line of `text` turned back into Unicode Vietnamese (NFC); other lines and line breaks are kept."""
    if not text:
        return text
    return "\n".join(
        unicodedata.normalize("NFC", line.translate(_TRANSLATE)) if looks_like_tcvn3(line) else line
        for line in text.split("\n")
    )
