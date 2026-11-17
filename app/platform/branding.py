"""Centralized web branding constants for H2Edu."""

from __future__ import annotations

from pathlib import Path

# the logo / favicon files below and the PDF stamp font live here (the V1 `app/static` is gone)
BRAND_ASSETS_DIR = Path(__file__).resolve().parent / "assets"

BRAND_NAME = "H2Edu"
BRAND_SLOGAN = "Học thông minh - Thi bứt phá"
BRAND_TAB_TITLE = f"{BRAND_NAME} | Hệ sinh thái Học tập & Luyện thi thông minh"
BRAND_SEO_DESCRIPTION = f"{BRAND_NAME} - Hệ sinh thái Học tập, Tài liệu & Luyện thi toàn diện"
BRAND_HERO_TITLE = f"{BRAND_SLOGAN} cùng {BRAND_NAME}"
BRAND_HERO_SUBTITLE = "Hệ sinh thái tích hợp kho tài liệu, học ngoại ngữ và phòng luyện đề trực tuyến"
BRAND_FULL_TITLE = f"{BRAND_NAME} · {BRAND_SLOGAN}"

BRAND_LOGO_MASTER_PATH = "img/logo.png"
BRAND_LOGO_128_PATH = "img/logo_128.png"
BRAND_LOGO_256_PATH = "img/logo_256.png"
BRAND_LOGO_TRANSPARENT_PATH = "img/logo_transparent.png"
BRAND_LOGO_TRANSPARENT_128_PATH = "img/logo_transparent_128.png"
BRAND_FAVICON_PATH = "img/favicon.png"
