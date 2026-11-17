"""The site adapters a crawler source can name: ``configs/sites/<site_id>.yaml`` (seeds, follow rules, table of
contents, parser), keyed by ``site_id``. A crawler source's ``adapter_key`` is that ``site_id``.

Only configs whose parser is registered (`sites/`) are offered; the directory is ``SITE_CONFIGS_DIR`` or the repo's
``configs/sites`` (both Docker images copy ``configs/``).
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

from app.modules.parsers.internal.web.models import ParsedPage, SiteConfig
from app.modules.parsers.internal.web.sites.base import all_parsers, get_parser

_DEFAULT_DIR = Path(__file__).resolve().parents[5] / "configs" / "sites"


def configs_dir() -> Path:
    return Path(os.environ.get("SITE_CONFIGS_DIR") or _DEFAULT_DIR)


@lru_cache(maxsize=4)
def _load(directory: str) -> dict[str, SiteConfig]:
    parsers = all_parsers()
    out: dict[str, SiteConfig] = {}
    for path in sorted(Path(directory).glob("*.yaml")):
        config = SiteConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        if config.parser in parsers:
            out[config.site_id] = config
    return out


def site_configs() -> dict[str, SiteConfig]:
    """Every usable site adapter, by `site_id`."""
    return _load(str(configs_dir()))


def site_config(adapter_key: str | None) -> SiteConfig | None:
    return site_configs().get(adapter_key or "")


def parse_site_page(adapter_key: str, html: str, url: str) -> ParsedPage:
    """The questions of one detail page read by the source's site adapter. KeyError for an unknown adapter."""
    config = site_config(adapter_key)
    if config is None:
        raise KeyError(f"unknown site adapter {adapter_key!r}; known: {sorted(site_configs())}")
    return get_parser(config.parser)(html, url)
